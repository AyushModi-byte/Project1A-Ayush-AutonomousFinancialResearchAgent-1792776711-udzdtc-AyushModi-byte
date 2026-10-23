"""Check that the architecture specification matches the code (P54).

    python -m scripts.check_architecture

Compares ``docs/architecture_specification_final.md`` with the repository and prints every
disagreement; the exit code is 1 when there is one. It checks that:

* every module of every package, every tool in the manifest, every graph node, every span kind,
  every configuration file and every decision record is named in the document;
* the generated appendices (decision index, configuration index, module index) are current;
* the counts the text states (nodes, tools, metrics, error kinds, decisions) are the real ones;
* both diagrams exist as SVG and PNG and the Mermaid sources equal what the generator makes now;
* the document is at least ten pages (5,000 words at 500 words a page).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated

import typer
import yaml

from ara.config import project_root
from ara.error_policy import ErrorKind
from ara.models.enums import SpanKind
from graph.nodes import NODE_NAMES
from scripts.build_architecture import (
    DOC,
    PACKAGES,
    adr_index,
    config_index,
    graph_source,
    layers_source,
    module_index,
)
from tools.manifest import load_manifest

__all__ = ["app", "check", "main"]

app = typer.Typer(add_completion=False, help=__doc__)
MIN_WORDS = 5000
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _between(text: str, tag: str) -> str | None:
    found = re.search(rf"<!-- {tag}:START -->\n(.*?)\n<!-- {tag}:END -->", text, re.DOTALL)
    return found.group(1) if found else None


def _modules(root: Path) -> list[str]:
    names = []
    for package in (*PACKAGES, "scripts"):
        for path in (root / package).rglob("*.py"):
            if path.name != "__init__.py" and "__pycache__" not in path.parts:
                names.append(
                    f"{package}/{path.relative_to(root / package).with_suffix('').as_posix()}"
                )
    return names


def _metric_count(root: Path) -> int:
    raw = yaml.safe_load((root / "evaluation" / "metric_specs.yaml").read_text(encoding="utf-8"))
    items = raw["metrics"] if isinstance(raw, dict) and "metrics" in raw else raw
    return len(items)


def _diagram_problems(root: Path) -> list[str]:
    out: list[str] = []
    docs = root / "docs"
    for name, expected in (
        ("architecture_diagram", layers_source(root)),
        ("architecture_graph", graph_source()),
    ):
        source = docs / f"{name}.mmd"
        if not source.exists():
            out.append(f"{name}.mmd is missing")
        elif source.read_text(encoding="utf-8") != expected:
            out.append(f"{name}.mmd is out of date: run python -m scripts.build_architecture")
        svg, png = docs / f"{name}.svg", docs / f"{name}.png"
        if not svg.exists() or b"<svg" not in svg.read_bytes()[:4000]:
            out.append(f"{name}.svg is missing or is not an SVG")
        if not png.exists() or png.read_bytes()[:8] != PNG_MAGIC:
            out.append(f"{name}.png is missing or is not a PNG")
    for ext in ("svg", "png"):
        top, inside = root / f"architecture_diagram.{ext}", docs / f"architecture_diagram.{ext}"
        if not top.exists() or not inside.exists() or top.read_bytes() != inside.read_bytes():
            out.append(f"architecture_diagram.{ext} at the repository root differs from docs/")
    return out


def check(root: Path | None = None, doc: Path = DOC) -> list[str]:
    """Return every disagreement between the document and the repository."""
    base = root or project_root()
    path = base / doc
    if not path.exists():
        return [f"{doc} does not exist"]
    text = path.read_text(encoding="utf-8")
    problems: list[str] = []

    words = len(text.split())
    if words < MIN_WORDS:
        problems.append(f"the document has {words} words; at least {MIN_WORDS} (10 pages) needed")

    for tag, expected in (
        ("ADR-INDEX", adr_index(base)),
        ("CONFIG-INDEX", config_index(base)),
        ("MODULE-INDEX", module_index(base)),
    ):
        found = _between(text, tag)
        if found is None:
            problems.append(f"the {tag} markers are missing")
        elif found != expected:
            problems.append(f"the {tag} appendix is out of date: run scripts.build_architecture")

    problems += [f"module not named: {m}" for m in sorted(_modules(base)) if f"`{m}`" not in text]
    problems += [f"tool not named: {t}" for t in load_manifest().tools if f"`{t}`" not in text]
    problems += [f"graph node not named: {n}" for n in NODE_NAMES if f"`{n}`" not in text]
    problems += [f"span kind not named: {k.value}" for k in SpanKind if f"`{k.value}`" not in text]
    configs = sorted(p.name for p in (base / "config").glob("*.yaml"))
    problems += [f"config file not named: {c}" for c in configs if f"`{c}`" not in text]

    decisions = len(adr_index(base).splitlines())
    stated = {
        f"The graph has {len(NODE_NAMES)} nodes": "graph node count",
        f"{len(ErrorKind)} error kinds": "error kind count",
        f"{len(list(SpanKind))} span kinds": "span kind count",
        f"The registry holds {len(load_manifest().tools)} tools": "tool count",
        f"{_metric_count(base)} metrics": "metric count",
        f"{decisions} architecture decision records": "decision count",
    }
    problems += [
        f"stated {what} is not the real one ({s!r} not found)"
        for s, what in stated.items()
        if s not in text
    ]
    problems += _diagram_problems(base)
    return problems


@app.command()
def main(
    doc: Annotated[Path, typer.Option(help="The specification to check.")] = DOC,
) -> None:
    """Print every disagreement and exit 1 if there is one."""
    problems = check(doc=doc)
    if problems:
        for line in problems:
            typer.echo(f"FAIL {line}")
        raise typer.Exit(1)
    typer.echo("architecture specification matches the repository")


if __name__ == "__main__":
    app()
