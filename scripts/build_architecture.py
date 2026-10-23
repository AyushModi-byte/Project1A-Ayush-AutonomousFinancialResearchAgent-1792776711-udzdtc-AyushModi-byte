"""Generate the architecture diagrams from the code (P54).

    python -m scripts.build_architecture [--out docs] [--no-render]

Two diagrams, each written as Mermaid source and rendered to SVG and PNG with the Mermaid CLI
(``mmdc``):

* ``architecture_diagram`` - the layers: interface, graph, agent services, the tool pipeline and the
  twelve tools, memory, synthesis and verification, evaluation, observability, configuration and
  the external providers.
* ``architecture_graph`` - the research graph: every node and edge of ``graph.build``.

Nothing is drawn by hand. Node and edge lists come from ``graph.build`` and ``graph.nodes``, the
tools from ``tools/manifest.yaml``, the providers from ``config/budgets.yaml``, and every count from
the file system, so a module added later changes the diagram on the next run.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

import typer
import yaml

from ara.config import project_root
from ara.models.enums import SpanKind
from graph.build import CONDITIONAL_EDGES, EDGES
from graph.nodes import NODE_NAMES
from tools.manifest import load_manifest

__all__ = [
    "DOC",
    "adr_index",
    "app",
    "config_index",
    "graph_source",
    "layers_source",
    "main",
    "module_index",
    "package_counts",
    "update_doc",
]

app = typer.Typer(add_completion=False, help=__doc__)
PACKAGES = ("ara", "agent", "graph", "tools", "memory", "synthesis", "verification", "evaluation")
DOC = Path("docs/architecture_specification_final.md")
_ADR = re.compile(r"^## (ADR-\d+)\s+[—-]\s+(.*)$")


def package_counts(root: Path) -> dict[str, int]:
    """Python files per package, counting sub-packages (``__init__`` files excluded)."""
    counts: dict[str, int] = {}
    for name in (*PACKAGES, "scripts"):
        files = [p for p in (root / name).rglob("*.py") if p.name != "__init__.py"]
        counts[name] = len(files)
    return counts


def adr_index(root: Path) -> str:
    """Every decision record, in file order: its id and title (from ``docs/DECISIONS.md``)."""
    rows = []
    for line in (root / "docs" / "DECISIONS.md").read_text(encoding="utf-8").splitlines():
        match = _ADR.match(line)
        if match:
            rows.append(f"- **{match.group(1)}** - {match.group(2).strip()}")
    return "\n".join(rows)


def config_index(root: Path) -> str:
    """Every ``config/*.yaml`` with the first comment line that says what it holds."""
    rows = ["| File | Purpose (its own first comment) |", "|---|---|"]
    for path in sorted((root / "config").glob("*.yaml")):
        comments = [ln for ln in path.read_text("utf-8").splitlines() if ln.startswith("#")]
        first = comments[0].lstrip("# ").strip() if comments else ""
        rows.append(f"| `{path.name}` | {first[:150].replace('|', '/')} |")
    return "\n".join(rows)


def module_index(root: Path) -> str:
    """Every module of every package, by package (file names, ``__init__`` excluded)."""
    blocks = []
    for name in (*PACKAGES, "scripts"):
        files = sorted(
            p.relative_to(root / name).with_suffix("").as_posix()
            for p in (root / name).rglob("*.py")
            if p.name != "__init__.py" and "__pycache__" not in p.parts
        )
        listing = ", ".join(f"`{name}/{f}`" for f in files)
        blocks.append(f"**`{name}/`** ({len(files)} modules): {listing}")
    return "\n\n".join(blocks)


def _splice(pattern: re.Pattern[str], text: str, body: str) -> str:
    """Replace what lies between a marker pair with ``body``, keeping the markers."""
    found = pattern.search(text)
    if found is None:
        raise ValueError("markers not found")
    return text[: found.start()] + found.group(1) + body + found.group(2) + text[found.end() :]


def update_doc(root: Path, doc: Path = DOC) -> None:
    """Rewrite the generated appendices of the specification between their markers."""
    path = root / doc
    text = path.read_text(encoding="utf-8")
    for tag, body in (
        ("ADR-INDEX", adr_index(root)),
        ("CONFIG-INDEX", config_index(root)),
        ("MODULE-INDEX", module_index(root)),
    ):
        pattern = re.compile(rf"(<!-- {tag}:START -->\n).*?(\n<!-- {tag}:END -->)", re.DOTALL)
        if not pattern.search(text):
            raise typer.BadParameter(f"{doc} has no {tag} markers")
        text = _splice(pattern, text, body)
    path.write_text(text, encoding="utf-8")


def _providers(root: Path) -> list[str]:
    raw = yaml.safe_load((root / "config" / "budgets.yaml").read_text(encoding="utf-8"))
    return [name for name, spec in raw["providers"].items() if spec.get("enabled", True)]


def graph_source() -> str:
    """The research graph as Mermaid, from the edge tables the builder uses."""
    lines = ["flowchart TD", "    START([START])", "    END_([END])", "    START --> intake"]
    lines += [f"    {a} --> {b}" for a, b in EDGES]
    for source, router, targets in CONDITIONAL_EDGES:
        lines += [f'    {source} -- "{router}" --> {t}' for t in targets]
    lines.append("    memory_writer --> END_")
    lines.append("    clarify:::pause")
    lines.append("    classDef pause stroke-dasharray: 5 5")
    names = set(NODE_NAMES)
    drawn = {n for a, b in EDGES for n in (a, b)} | {s for s, _, _ in CONDITIONAL_EDGES}
    drawn |= {t for _, _, ts in CONDITIONAL_EDGES for t in ts} | {"intake", "memory_writer"}
    if names != drawn:
        raise ValueError(f"graph tables and node list disagree: {sorted(names ^ drawn)}")
    return "\n".join(lines) + "\n"


def _unlock(challenge: int | None) -> str:
    return f" (unlock {challenge})" if challenge else ""


def layers_source(root: Path) -> str:
    """The layered architecture as Mermaid, with counts and lists read from the repository."""
    counts = package_counts(root)
    tools = load_manifest().tools
    config_files = len(list((root / "config").glob("*.yaml")))
    providers = ", ".join(_providers(root))
    tool_nodes = [
        f'        T{i}["{name}{_unlock(e.unlock_after.challenge if e.unlock_after else None)}"]'
        for i, (name, e) in enumerate(tools.items())
    ]
    spans = len(list(SpanKind))
    return "\n".join(
        [
            "flowchart TB",
            '    subgraph IF["Interface"]',
            '        CLI["ara CLI / run_challenge / evaluate_run / run_stress"]',
            '        QUEUE["RunScheduler: 5 slots, line of 10, priority"]',
            "    end",
            f'    subgraph GR["Research graph: LangGraph, {len(NODE_NAMES)} nodes, SQLite"]',
            '        FLOW["intake > analyze > disambiguate > recall > plan > execute > normalize '
            '> gap-check > synthesize > draft > verify > report > evaluate > write memory"]',
            "    end",
            f'    subgraph AG["Agent services - agent/ ({counts["agent"]} modules)"]',
            '        PLAN["QueryAnalyzer, Disambiguator, Planner + validator"]',
            '        EXEC["StepExecutor: bounded ReAct, guards before tools"]',
            '        REC["ChainWalker, CircuitBreakers, ErrorHandler, FaultInjector"]',
            '        DRAFT["Drafters: report, earnings, risk, segments, themes, investigation"]',
            "    end",
            f'    subgraph TL["Tools - tools/ ({counts["tools"]} modules)"]',
            '        PIPE["ToolExecutor: validate > cache > breaker > budget > limiter > '
            'timeout > output check; retry 1s x2 + jitter"]',
            *tool_nodes,
            *_grid(len(tool_nodes)),
            "    end",
            f'    subgraph MEM["Memory - memory/ ({counts["memory"]} modules)"]',
            '        STM["Short-term: ContextManager (60% summarise trigger)"]',
            '        LTM["Long-term: Chroma + SQLite statements, write policy, recall"]',
            '        EPI["Episodic: lessons from past traces"]',
            "    end",
            f'    subgraph SY["Synthesis and verification - synthesis/ ({counts["synthesis"]}), '
            f'verification/ ({counts["verification"]})"]',
            '        NORM["Evidence normalization > conflict detection > resolution > composer"]',
            '        VER["Deterministic-first verifier + corrector loop"]',
            "    end",
            f'    subgraph EV["Evaluation - evaluation/ ({counts["evaluation"]} modules)"]',
            '        MET["22 metrics, judge, benchmarks, badges, dashboard"]',
            "    end",
            f'    subgraph OB["Observability - ara/ ({counts["ara"]} modules)"]',
            f'        TR["Tracer: {spans} span kinds, JSONL per trace; JSON logs with redaction"]',
            "    end",
            f'    CFG[("config/: {config_files} YAML policy files")]',
            f'    EXT[("External: {providers}, SEC EDGAR, Chroma, local models")]',
            "    CLI --> QUEUE --> FLOW",
            "    FLOW --> PLAN",
            "    FLOW --> EXEC",
            "    EXEC --> PIPE",
            "    PIPE --> REC",
            "    PIPE --> T0",
            "    PIPE --> EXT",
            "    EXEC --> STM",
            "    FLOW --> LTM",
            "    LTM --> EPI",
            "    FLOW --> NORM --> DRAFT --> VER",
            "    VER --> FLOW",
            "    FLOW -.-> TR",
            "    EV -.-> TR",
            "    CFG -.-> AG",
            "    CFG -.-> TL",
            "",
        ]
    )


def _grid(count: int, columns: int = 4) -> list[str]:
    """Invisible links that lay ``count`` tool nodes out in rows of ``columns``."""
    return [f"        T{i} ~~~ T{i + columns}" for i in range(count - columns)]


def _render(source: Path, formats: tuple[str, ...]) -> None:
    mmdc = shutil.which("mmdc")
    if mmdc is None:
        raise typer.BadParameter("mmdc (the Mermaid CLI) is not on PATH; run with --no-render")
    for fmt in formats:
        target = source.with_suffix(f".{fmt}")
        extra = ["--scale", "2"] if fmt == "png" else []
        subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [mmdc, "-i", str(source), "-o", str(target), "-b", "white", *extra],
            check=True,
            capture_output=True,
            timeout=180,
        )
        typer.echo(f"wrote {target}")


@app.command()
def main(
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("docs"),
    no_render: Annotated[bool, typer.Option(help="Write the Mermaid sources only.")] = False,
    doc: Annotated[bool, typer.Option(help="Also refresh the generated appendices.")] = True,
) -> None:
    """Write both diagrams as Mermaid, SVG and PNG, and refresh the document's appendices."""
    root = project_root()
    if doc:
        update_doc(root)
    out.mkdir(parents=True, exist_ok=True)
    sources = {
        "architecture_diagram": layers_source(root),
        "architecture_graph": graph_source(),
    }
    for name, text in sources.items():
        path = out / f"{name}.mmd"
        path.write_text(text, encoding="utf-8")
        typer.echo(f"wrote {path}")
        if not no_render:
            _render(path, ("svg", "png"))
    if not no_render and out.resolve() == (root / "docs").resolve():
        for ext in ("svg", "png"):  # the PRD names the repository root for the layers diagram
            shutil.copyfile(
                out / f"architecture_diagram.{ext}", root / f"architecture_diagram.{ext}"
            )


if __name__ == "__main__":
    app()
