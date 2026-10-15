"""Citation verification (P31; PRD §45, Blueprint §10 stage 5).

The citation checker answers four questions, none of which the drafter's say-so can settle:

1. **Does the evidence exist in this run?** (resolved in :mod:`verification.mapping`; an id that
   resolves nowhere is an invented citation.)
2. **Was the URL or accession actually retrieved?** A source is retrieved when the run's evidence
   store holds a record with that URL or accession and a retrieval time that is not in the future. A
   URL or accession written in a claim's text that no record carries was never fetched.
3. **Does the snippet support the claim?** When the cited record keeps a snippet that contains
   figures and none of them is the claimed one, the snippet does not support the claim.
4. **Is the link still reachable?** Optional (PRD §45): a cached HEAD check, injected; a link that
   cannot be checked is not a finding.

The bibliography (:class:`~ara.models.report.Citation`) is checked against the same store by
:func:`check_bibliography`.
"""

from __future__ import annotations

import re
from typing import Final

from ara.models.evidence import Evidence
from ara.models.report import Citation
from verification.claims import Subject
from verification.compare import digits_match
from verification.context import VerificationContext
from verification.figures import canonical_of_quantity, extract_figures
from verification.mapping import Mapped
from verification.models import Check, Issue, IssueCode

__all__ = ["check_bibliography", "check_citations"]

_URL: Final = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
_ACCESSION: Final = re.compile(r"\b\d{10}-\d{2}-\d{6}\b")


def _norm(url: str) -> str:
    return url.rstrip(".,;:/").lower()


def _retrieved(ctx: VerificationContext) -> tuple[set[str], set[str]]:
    urls: set[str] = set()
    accessions: set[str] = set()
    for item in ctx.evidence.values():
        if item.source.url:
            urls.add(_norm(item.source.url))
        if item.source.accession:
            accessions.add(item.source.accession)
    return urls, accessions


def _snippet_unsupported(subject: Subject, item: Evidence, ctx: VerificationContext) -> bool:
    """Return True when ``item``'s snippet states figures and not the claimed one."""
    snippet, asserted = item.source.snippet, subject.asserted
    if not snippet or asserted is None or item.quantity is None:
        return False
    cfg = ctx.config.numeric
    figures = extract_figures(snippet, bare_floor=0)
    if not figures:
        return False
    claimed = abs(asserted.canonical)
    if any(digits_match(abs(f.canonical), claimed, cfg) for f in figures):
        return False
    return digits_match(abs(canonical_of_quantity(item.quantity)), claimed, cfg)


async def check_citations(
    subject: Subject, mapped: Mapped, supporting: tuple[Evidence, ...], ctx: VerificationContext
) -> list[Issue]:
    """Check the provenance of what ``subject`` cites; returns findings beyond id resolution."""
    sev = ctx.config.severity
    issues: list[Issue] = []
    urls, accessions = _retrieved(ctx)
    for item in mapped.all_evidence:
        if item.source.retrieved_at > ctx.now:
            issues.append(
                Issue(
                    code=IssueCode.CITATION_PROVENANCE,
                    check=Check.CITATION,
                    severity=sev[IssueCode.CITATION_PROVENANCE],
                    message=f"{item.evidence_id} claims to have been retrieved at "
                    f"{item.source.retrieved_at:%Y-%m-%d %H:%M}, after this run's clock",
                    evidence_ids=(item.evidence_id,),
                )
            )
    text = subject.claim.text
    unseen = [u for u in _URL.findall(text) if _norm(u) not in urls]
    unseen += [a for a in _ACCESSION.findall(text) if a not in accessions]
    if unseen:
        issues.append(
            Issue(
                code=IssueCode.CITATION_PROVENANCE,
                check=Check.CITATION,
                severity=sev[IssueCode.CITATION_PROVENANCE],
                message=f"the text cites {', '.join(unseen)}, which no source retrieved in "
                "this run "
                "carries (an invented citation)",
            )
        )
    if ctx.config.citations.check_snippets:
        for item in supporting:
            if _snippet_unsupported(subject, item, ctx):
                issues.append(
                    Issue(
                        code=IssueCode.SNIPPET_MISMATCH,
                        check=Check.CITATION,
                        severity=sev[IssueCode.SNIPPET_MISMATCH],
                        message=f"the snippet kept for {item.evidence_id} states figures, and the "
                        "claimed one is not among them",
                        evidence_ids=(item.evidence_id,),
                    )
                )
    if ctx.links is not None:
        for item in mapped.evidence:
            url = item.source.url
            if url and url.lower().startswith("http") and await ctx.links.reachable(url) is False:
                issues.append(
                    Issue(
                        code=IssueCode.LINK_UNREACHABLE,
                        check=Check.CITATION,
                        severity=sev[IssueCode.LINK_UNREACHABLE],
                        message=f"{url} did not answer a HEAD request",
                        evidence_ids=(item.evidence_id,),
                    )
                )
    return issues


def check_bibliography(
    citations: tuple[Citation, ...], ctx: VerificationContext
) -> tuple[list[Citation], list[str]]:
    """Return the bibliography entries that match the run's records, and a note per entry dropped.

    An entry survives only when its evidence exists and its URL and accession are the ones the
    record carries.
    """
    kept: list[Citation] = []
    notes: list[str] = []
    for entry in citations:
        record = ctx.evidence.get(entry.evidence_id)
        if record is None:
            notes.append(
                f"bibliography entry {entry.marker} cites {entry.evidence_id}, which is not in "
                "this run"
            )
        elif entry.url and (
            record.source.url is None or _norm(entry.url) != _norm(record.source.url)
        ):
            notes.append(
                f"bibliography entry {entry.marker}: the URL is not the one {entry.evidence_id} "
                "was retrieved from"
            )
        elif entry.accession and entry.accession != record.source.accession:
            notes.append(
                f"bibliography entry {entry.marker}: the accession is not the one "
                f"{entry.evidence_id} carries"
            )
        else:
            kept.append(entry)
    return kept, notes
