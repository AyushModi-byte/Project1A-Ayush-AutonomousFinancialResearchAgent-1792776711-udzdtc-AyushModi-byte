"""The evidence digest: what of the evidence store the prompt gets to see (PRD §23; MEM-001).

Large tool outputs live in the evidence store; the prompt carries one short line per item, with its
id, so the model can cite what it cannot read in full. Which lines fit is decided here and is
deterministic: evidence that pinned findings or recent steps cite comes first, then better source
tiers, then newer; but selection is **source-diversity aware** - it takes one line from each source
in turn, so a single chatty source (forty news chunks) cannot crowd out the filing and the data
provider the way a plain best-first cut would.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from ara.models.evidence import Evidence
from memory.context_policy import DigestPolicy
from memory.context_tokens import TokenCounter

__all__ = ["DigestItem", "evidence_line", "group_line", "select_diverse", "source_key"]


@dataclass(frozen=True, slots=True)
class DigestItem:
    """One candidate line of the digest.

    Args:
        key: Group name for a chunked document, else the evidence id.
        ids: The evidence ids the line stands for (a chunked document has many).
        line: The line as it would appear.
        tier: Best (lowest) source tier among the ids.
        source: The source it came from (host, else tool), the diversity key.
        seq: Order of arrival; newer is larger.
        referenced: A pinned finding or recent step cites one of the ids.
    """

    key: str
    ids: tuple[str, ...]
    line: str
    tier: int
    source: str
    seq: int
    referenced: bool = False


def source_key(evidence: Evidence) -> str:
    """Return the diversity key of a record: its URL's host, else the tool that fetched it."""
    src = evidence.source
    host = (urlsplit(src.url).hostname or "").removeprefix("www.") if src.url else ""
    return host or src.tool


def _cut(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def evidence_line(evidence: Evidence, policy: DigestPolicy) -> str:
    """Return a one-line description of ``evidence``: id, tier, what it says, where from."""
    tier = f"T{evidence.source.tier}"
    where = source_key(evidence)
    if evidence.quantity is not None:
        q = evidence.quantity
        scale = "" if q.scale.value == "units" else f" {q.scale.value}"
        unit = q.currency or q.unit.value
        when = (
            evidence.period.fiscal_label
            if evidence.period
            else (evidence.as_of.date().isoformat() if evidence.as_of else "")
        )
        what = " ".join(part for part in (evidence.entity_id, evidence.metric, when) if part)
        body = f"{what}: {q.value:,}{scale} {unit}".strip()
    else:
        body = _cut(evidence.text or "", policy.lead_chars)
    return _cut(f"{evidence.evidence_id} {tier} {body} ({where})", policy.line_max_chars)


def group_line(ids: Sequence[str], lead: str, tier: int, label: str, policy: DigestPolicy) -> str:
    """Return the line for a chunked document: its id range, a lead, and how many chunks."""
    span = ids[0] if len(ids) == 1 else f"{ids[0]}..{ids[-1]}"
    head, tail = f"{span} T{tier} {label}: ", f" ({len(ids)} chunk(s))"
    room = max(10, min(policy.lead_chars, policy.line_max_chars - len(head) - len(tail)))
    return f"{head}{_cut(lead, room)}{tail}"


def select_diverse(
    items: Sequence[DigestItem], limit_tokens: int, counter: TokenCounter
) -> tuple[list[DigestItem], list[DigestItem]]:
    """Choose the items that fit ``limit_tokens``, one source at a time in turn.

    Within a source: referenced first, then better tier, then newer. Sources take turns in the
    order of their best item. An item that does not fit is skipped (a shorter one may), never
    truncated. Returns (chosen in prompt order, omitted).
    """
    buckets: dict[str, list[DigestItem]] = {}
    for item in items:
        buckets.setdefault(item.source, []).append(item)
    for bucket in buckets.values():
        bucket.sort(key=lambda i: (not i.referenced, i.tier, -i.seq, i.key))
    order = sorted(buckets, key=lambda s: (not buckets[s][0].referenced, buckets[s][0].tier, s))
    chosen: list[DigestItem] = []
    omitted: list[DigestItem] = []
    used = 0
    while any(buckets[s] for s in order):
        for source in order:
            if not buckets[source]:
                continue
            item = buckets[source].pop(0)
            cost = counter.count(item.line) + 1  # the newline
            if used + cost <= limit_tokens:
                chosen.append(item)
                used += cost
            else:
                omitted.append(item)
    chosen.sort(key=lambda i: (i.tier, -i.seq, i.key))
    return chosen, omitted
