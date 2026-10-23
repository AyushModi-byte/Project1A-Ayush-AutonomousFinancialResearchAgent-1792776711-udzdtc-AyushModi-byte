"""Draw the README's animation from a real trace (P57).

    python -m scripts.make_demo_gif [--trace results/traces/curated/challenge_1.trace.jsonl]
                                    [--metrics results/challenge_1.metrics.json]
                                    [--output docs/assets/demo.gif]

One frame per graph-node span of the run, in the order they ran: the nodes that have finished are
filled, the current one is highlighted with the time it took, and the counters (tool calls so far,
evidence records) are counted from the trace's own spans up to that moment. The last frame shows the
run's totals from its metrics file. Nothing is simulated: change the trace and the animation changes.
The default is the live Challenge 1 run (Microsoft profile, 2026-10-20); the clock is compressed, so a
frame is an event, not a second.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from PIL import Image, ImageDraw, ImageFont

from ara.config import project_root
from graph.nodes import NODE_NAMES

__all__ = ["app", "frames", "main"]

app = typer.Typer(add_completion=False, help=__doc__)
W, H = 1000, 430
BG, PANEL, TEXT, MUTED = (17, 24, 39), (31, 41, 55), (243, 244, 246), (156, 163, 175)
DONE, NOW, EDGE = (22, 101, 52), (245, 158, 11), (75, 85, 99)
ROWS = (NODE_NAMES[:7], NODE_NAMES[7:13], NODE_NAMES[13:])


def _font(size: int) -> Any:
    return ImageFont.load_default(size=size)


def events(trace: Path) -> list[dict[str, Any]]:
    """The graph-node spans of the trace in start order, each with its running counters."""
    spans = [json.loads(x) for x in trace.read_text(encoding="utf-8").splitlines() if x.strip()]
    spans.sort(key=lambda s: str(s["ts_start"]))
    out: list[dict[str, Any]] = []
    for span in spans:
        node = span["attrs"].get("node")
        if node in NODE_NAMES:
            before = [s for s in spans if s["ts_start"] <= span["ts_start"]]
            out.append(
                {
                    "node": node,
                    "ms": span["latency_ms"],
                    "calls": sum(1 for s in before if s["kind"] == "tool_call"),
                    "evidence": sum(1 for s in before if s["kind"] == "evidence"),
                }
            )
    return out


def _draw(done: set[str], now: str | None, line1: str, line2: str, footer: str) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((24, 16), "ARA-1  research graph", font=_font(22), fill=TEXT)
    d.text((24, 48), line1, font=_font(14), fill=MUTED)
    for r, names in enumerate(ROWS):
        n = len(names)
        gap = (W - 48 - n * 128) / max(n - 1, 1)
        for i, name in enumerate(names):
            x, y = 24 + i * (128 + gap), 92 + r * 78
            fill = NOW if name == now else DONE if name in done else PANEL
            d.rounded_rectangle([x, y, x + 128, y + 50], radius=8, fill=fill, outline=EDGE)
            colour = (17, 24, 39) if name == now else TEXT
            d.text((x + 8, y + 16), name, font=_font(13), fill=colour)
    d.rounded_rectangle([24, 336, W - 24, 408], radius=8, fill=PANEL, outline=EDGE)
    d.text((40, 346), line2, font=_font(16), fill=TEXT)
    d.text((40, 376), footer, font=_font(13), fill=MUTED)
    return img


def frames(trace: Path, metrics: Path) -> list[Image.Image]:
    """One image per node event plus a closing frame with the run's totals."""
    run = json.loads(metrics.read_text(encoding="utf-8"))["run"]
    stamp = f"{run['mode']} run {run['session_id']}; order and timings from its trace"
    done: set[str] = set()
    images: list[Image.Image] = []
    for e in events(trace):
        images.append(
            _draw(
                done,
                e["node"],
                stamp,
                f"{e['node']}   {e['ms'] / 1000:.1f} s",
                f"tool calls so far {e['calls']}   evidence records so far {e['evidence']}",
            )
        )
        done.add(e["node"])
    images.append(
        _draw(
            done,
            None,
            stamp,
            f"report written: {run['claims']} claims, all checked by the verifier",
            f"{run['evidence']} evidence records   {run['tool_calls']} tool calls   {run['spans']} trace spans",
        )
    )
    return images


@app.command()
def main(
    trace: Annotated[Path, typer.Option(help="The trace to draw.")] = Path(
        "results/traces/curated/challenge_1.trace.jsonl"
    ),
    metrics: Annotated[Path, typer.Option(help="The run's metrics file.")] = Path(
        "results/challenge_1.metrics.json"
    ),
    output: Annotated[Path, typer.Option(help="Where to write the GIF.")] = Path(
        "docs/assets/demo.gif"
    ),
) -> None:
    """Write the animation."""
    root = project_root()
    images = frames(root / trace, root / metrics)
    target = root / output
    target.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(
        target,
        save_all=True,
        append_images=images[1:],
        duration=[450] * (len(images) - 1) + [3500],
        loop=0,
        optimize=True,
    )
    typer.echo(f"wrote {output} ({len(images)} frames, {target.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    app()
