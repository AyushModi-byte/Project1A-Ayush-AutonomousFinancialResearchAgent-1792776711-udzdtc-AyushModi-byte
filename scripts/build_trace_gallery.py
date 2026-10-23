"""Build the trace gallery (P52).

    python -m scripts.build_trace_gallery            # writes docs/trace_gallery.md and results/traces/curated/
    python -m scripts.build_trace_gallery --check    # exit 1 if the committed gallery is out of date

Selects traces from real runs by behaviour (``scripts.trace_select``), writes a redacted copy of each
under ``results/traces/curated/`` and renders every one as a Thought -> Action -> Observation timeline
with span IDs. Everything except the commentary is computed from the spans. The commentary is a draft
built from the same facts and is marked ``DRAFT - USER REVIEW REQUIRED``: the author must read it and
make it theirs before the viva.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Annotated, Any

import typer

from ara.config import project_root
from ara.logging import redact
from scripts.trace_select import CRITERIA, Pick, RunTrace, Selection, load_traces, select

__all__ = ["app", "assert_clean", "build", "main", "render", "write_curated"]

app = typer.Typer(add_completion=False, help=__doc__)
GALLERY = Path("docs") / "trace_gallery.md"
LOG = Path("docs") / "optimization_log.md"
CURATED = Path("results") / "traces" / "curated"
SECRET_PATTERNS = re.compile(
    r"(sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|tvly-[A-Za-z0-9]{20,}"
    r"|Bearer\s+[A-Za-z0-9._-]{20,})"
)
DRAFT = "DRAFT — USER REVIEW REQUIRED"
Span = dict[str, Any]


def assert_clean(text: str) -> None:
    """Raise ``ValueError`` if ``text`` holds something that looks like an API key."""
    found = SECRET_PATTERNS.search(text)
    if found:
        raise ValueError(f"possible secret in output: {found.group(0)[:6]}...")


def _clip(value: object, limit: int = 150) -> str:
    text = str(redact(value)).replace("|", "/").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _facts(span: Span) -> str:
    """The span's attributes as ``key=value`` pairs, without the state-delta bookkeeping."""
    items = {k: v for k, v in span["attrs"].items() if k != "delta" and v not in (None, "")}
    return ", ".join(f"{k}={_clip(v, 60)}" for k, v in items.items())


def _seed(t: RunTrace) -> str:
    seeds = sorted(
        {str(s["attrs"]["seed"]) for s in t.of("injected_fault") if "seed" in s["attrs"]}
    )
    if seeds:
        return f"fault-injection seed {', '.join(seeds)}"
    state = project_root() / "results" / f"{t.name}.state.json"
    corpus = (
        set(re.findall(r"seed-corpus-\d+", state.read_text(encoding="utf-8")))
        if state.exists()
        else set()
    )
    if corpus:
        return f"live run on memory pre-filled by `scripts/seed_corpus.py` ({', '.join(sorted(corpus))})"
    return "none (live run, no seed)"


def _identity(t: RunTrace) -> list[str]:
    run = t.run
    return [
        f"- File: `results/traces/curated/{t.name}.trace.jsonl` (redacted copy of `results/traces/{t.name}.trace.jsonl`)",
        f"- Trace ID `{t.trace_id}`; session `{run.get('session_id', 'unknown')}`; mode `{run.get('mode', 'unknown')}`",
        f"- Recorded {t.generated_at[:10] or 'unknown'}; seed: {_seed(t)}",
        f"- Query: {_clip(run.get('query', 'unknown'), 220)}",
    ]


def _durations(t: RunTrace) -> str:
    calls = t.of("tool_call")
    spent = sum(int(s["attrs"].get("latency_ms") or 0) for s in calls)
    return f"{spent / 1000:.0f} s in tool calls"


def _summary(t: RunTrace) -> list[str]:
    kinds = Counter(s["kind"] for s in t.spans)
    attempts = t.of("attempt")
    usage = sum(int(s["attrs"].get("model_usage") or 0) for s in t.spans)
    lines = [
        "| What | Value |",
        "|---|---|",
        f"| Spans | {len(t.spans)} ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))}) |",
        f"| Steps / tool calls / attempts | {kinds['step']} / {kinds['tool_call']} / {len(attempts)} "
        f"({sum(1 for a in attempts if a['status'] == 'error')} failed) |",
        f"| Injected faults / fallbacks / guards | {kinds['injected_fault']} / {kinds['fallback']} / {kinds['guard']} |",
        f"| Conflicts / resolutions | {kinds['conflict']} / {kinds['resolution']} |",
        f"| Model tokens recorded on spans | {usage:,} |",
        f"| Time | {_durations(t)} |",
    ]
    return lines + _scores(t)


def _scores(t: RunTrace) -> list[str]:
    path = project_root() / "results" / f"{t.name}.metrics.json"
    if not path.exists():
        return ["| Metrics | no metrics file for this run |"]
    outcomes = json.loads(path.read_text(encoding="utf-8")).get("outcomes", [])
    scored = [o["result"] for o in outcomes if o.get("result", {}).get("value") is not None]
    text = ", ".join(f"{r['metric_id']} {r['value']:.2f}" for r in scored[:12])
    return [f"| Metrics (`results/{t.name}.metrics.json`) | {text or 'none scored'} |"]


def _timeline(t: RunTrace) -> list[str]:
    rows: list[list[str]] = []
    step = "-"
    for span in t.spans:
        kind = span["kind"]
        if kind == "step":
            step = span["name"]
        elif kind == "thought":
            a = span["attrs"]
            what = (
                f"chose `{a.get('chosen_tool')}`"
                if a.get("action") == "call_tool"
                else "finish step"
            )
            memo = ", memory checked first" if a.get("memory_checked") else ""
            rows.append([f"`{step}`", f"{what}{memo} (`{span['span_id']}`)", "", ""])
        elif not rows:
            continue
        elif kind == "tool_call":
            a = span["attrs"]
            how = "cache" if a.get("cache_hit") else f"{a.get('attempts', 0)} attempt(s)"
            rows[-1][2] += (
                f"`{span['name']}` via {how}, {a.get('latency_ms', 0)} ms (`{span['span_id']}`) "
            )
            rows[-1][3] += (
                f"status {a.get('status')}"
                + (f", error {a['error_kind']}" if a.get("error_kind") else "")
                + "; "
            )
        elif kind in ("attempt", "injected_fault", "fallback", "guard"):
            rows[-1][3] += (
                f"{kind} {span['name']}: {_clip(_facts(span), 110)} (`{span['span_id']}`); "
            )
    return ["| Step | Thought | Action | Observation |", "|---|---|---|---|"] + [
        "| " + " | ".join(c.strip() or "-" for c in r) + " |" for r in rows
    ]


def _key_spans(t: RunTrace, picks: list[Pick], titles: dict[str, str]) -> list[str]:
    by_id = {str(s["span_id"]): s for s in t.spans}
    out: list[str] = []
    for pick in picks:
        out.append(f"*{titles[pick.criterion]}*")
        out += [
            f"- `{i}` {by_id[i]['kind']} `{by_id[i]['name']}` ({by_id[i]['status']}): "
            f"{_clip(_facts(by_id[i]), 230)}"
            for i in pick.evidence
            if i in by_id
        ]
    return out


def _commentary(t: RunTrace) -> list[str]:
    calls, attempts = t.of("tool_call"), t.of("attempt")
    cached = [c for c in calls if c["attrs"].get("cache_hit")]
    failed = [a for a in attempts if a["status"] == "error"]
    degraded = [s for s in t.spans if s["status"] == "degraded"]
    slow = max(calls, key=lambda c: int(c["attrs"].get("latency_ms") or 0), default=None)
    methods = Counter(str(s["attrs"].get("method")) for s in t.of("resolution"))
    done = [s for s in t.of("step") if s["attrs"].get("status") == "done"]
    well = [
        f"- {len(done)} of {len(t.of('step'))} steps finished; {len(cached)} of {len(calls)} tool calls came from the cache."
    ]
    if t.of("injected_fault"):
        well.append(
            f"- {len(failed)} attempts failed and the run still finished ({len(t.of('fallback'))} fallback walk(s))."
        )
    if methods:
        well.append(f"- Conflicts were resolved by method: {dict(methods)}.")
    names = ", ".join("`" + str(s["span_id"]) + "`" for s in degraded[:5]) or "none"
    better = [f"- {len(degraded)} spans ended `degraded`: {names}."]
    if slow is not None:
        better.append(
            f"- Slowest tool call: `{slow['name']}` at {slow['attrs'].get('latency_ms')} ms (`{slow['span_id']}`)."
        )
    if failed:
        better.append(
            f"- {len(failed)} failed attempts, first at `{failed[0]['span_id']}` ({failed[0]['attrs'].get('error_kind')})."
        )
    return [
        f"**Commentary — {DRAFT}.** Written by Claude Code from the facts above; the author must check, edit and own it.",
        "",
        "*Did well (draft):*",
        *well,
        "",
        "*Could improve (draft):*",
        *better,
    ]


def _log_excerpt(t: RunTrace) -> list[str]:
    """The optimization log's own account of this run's challenge, quoted."""
    log = (project_root() / LOG).read_text(encoding="utf-8")
    section = re.search(rf"^## Challenge {t.challenge} .*?(?=^## |\Z)", log, re.M | re.S)
    defect = re.search(r"^Defects fixed.*$", section.group(0), re.M) if section else None
    if defect is None:
        return []
    return [
        f"**What `docs/optimization_log.md` records for Challenge {t.challenge}** (quoted, not derived from the trace):",
        "",
        f"> {defect.group(0)}",
        "",
        "The trace shows a call the tool rejected (the fallback spans above) and a later call to the same tool. "
        "The quoted defects do not name that rejection; the log's run table for this challenge names a related earlier fix "
        "('metric-name spelling accepted by financial_data_api'). Whether the two are the same defect is for the author "
        "to confirm from the log; the gallery does not claim it.",
        "",
    ]


def render(selection: Selection) -> str:
    """The gallery document, built only from the selected spans."""
    titles = {c.key: c.title for c in CRITERIA}
    out = [
        "# Trace gallery",
        "",
        f"{len(selection.by_trace())} annotated traces from real runs, chosen by `scripts/build_trace_gallery.py` from "
        "`results/traces/*.trace.jsonl` by what each trace shows. Every tool call, attempt, fault, fallback and guard "
        "below is one span, cited by its ID, and each ID can be looked up in the curated JSONL file named in its section.",
        "",
        "How to read a section: **Thought** is the executor's recorded decision (the tool it chose and whether memory was "
        "checked first; the trace stores the decision, not free text), **Action** is the tool call it made, "
        "**Observation** is what the retry layer, fault gate, fallback chain and duplicate-call guard recorded. "
        "Facts and timelines are computed from the spans. Only the commentary is a draft.",
        "",
        "Secrets: every curated file and every rendered line goes through the central redaction filter, and "
        "`tests/unit/test_trace_gallery.py` scans the output for key patterns.",
        "",
        "## Selection",
        "",
        "| Criterion | Trace | Evidence spans |",
        "|---|---|---|",
    ]
    for p in selection.picks:
        out.append(
            f"| {titles[p.criterion]} | `{p.trace.name}` | {', '.join(f'`{i}`' for i in p.evidence)} |"
        )
    for c in selection.unmet:
        out.append(
            f"| {c.title} | **none of the recorded traces shows it** | {c.note or 'no matching span'} |"
        )
    out += [
        "",
        "A criterion with no matching span is reported above, not filled with a weaker trace. The circuit breaker is "
        "exercised in `tests/stress/` (the failure matrix) and trips in unit tests, but no recorded real run tripped it "
        "(TD-229), so the gallery has no breaker trace.",
        "",
    ]
    for n, (trace, picks) in enumerate(selection.by_trace(), start=1):
        shown = " + ".join(titles[p.criterion] for p in picks)
        out += [
            f"## {n}. {shown}",
            "",
            *_identity(trace),
            "",
            *_summary(trace),
            "",
            "**Spans that show it**",
            "",
            *_key_spans(trace, picks, titles),
            "",
            *(_log_excerpt(trace) if any(p.criterion == "poor_decision" for p in picks) else []),
            "**Timeline (Thought → Action → Observation)**",
            "",
            *_timeline(trace),
            "",
            *_commentary(trace),
            "",
        ]
    text = "\n".join(out) + "\n"
    assert_clean(text)
    return text


def write_curated(selection: Selection, root: Path) -> list[Path]:
    """Write a redacted JSONL copy of each selected trace; return the paths."""
    target = root / CURATED
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for trace, _ in selection.by_trace():
        lines = [json.dumps(redact(dict(s)), sort_keys=True) for s in trace.spans]
        body = "\n".join(lines) + "\n"
        assert_clean(body)
        path = target / f"{trace.name}.trace.jsonl"
        path.write_text(body, encoding="utf-8")
        written.append(path)
    return written


def build(root: Path | None = None) -> tuple[str, Selection]:
    """Select, render and return the gallery text with its selection."""
    selection = select(load_traces(root))
    return render(selection), selection


@app.command()
def main(
    check: Annotated[
        bool, typer.Option(help="Exit 1 if the committed gallery is out of date.")
    ] = False,
) -> None:
    """Write the gallery and the curated traces."""
    root = project_root()
    text, selection = build(root)
    if check:
        current = (root / GALLERY).read_text(encoding="utf-8") if (root / GALLERY).exists() else ""
        if current != text:
            typer.echo(
                "FAIL docs/trace_gallery.md is out of date: run python -m scripts.build_trace_gallery"
            )
            raise typer.Exit(1)
        typer.echo("trace gallery is current")
        return
    (root / GALLERY).write_text(text, encoding="utf-8")
    paths = write_curated(selection, root)
    typer.echo(
        f"wrote {GALLERY} and {len(paths)} curated traces; unmet: {[c.key for c in selection.unmet]}"
    )


if __name__ == "__main__":
    app()
