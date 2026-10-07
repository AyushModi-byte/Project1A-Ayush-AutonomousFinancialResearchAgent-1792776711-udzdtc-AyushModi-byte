"""Deterministic charts for ``report_generator`` (matplotlib, saved to ``results/assets/``).

The same :class:`~ara.models.report_blocks.ChartSpec` always produces the same file name and the
same bytes: the name is a hash of the spec, the figure is drawn on matplotlib's own ``Figure`` (no
pyplot state, no display backend), the style is fixed, and the PNG carries no software version or
timestamp. A chart is a picture of numbers the report already cites, so it never adds data.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Final

from ara.errors import AraError
from ara.models.enums import ErrorClass
from ara.models.report_blocks import ChartSpec
from tools.report_config import ReportPolicy

__all__ = ["ChartError", "ChartWriter", "chart_filename"]

_PNG_METADATA: Final[dict[str, str | None]] = {"Software": None}


class ChartError(AraError):
    """A chart could not be drawn or saved; the renderer falls back to a table."""

    error_class = ErrorClass.QUALITY


def chart_filename(spec: ChartSpec) -> str:
    """Return the content-addressed file name for ``spec``."""
    digest = hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()[:12]
    return f"chart-{digest}.png"


class ChartWriter:
    """Draws charts into ``assets_dir``.

    Args:
        assets_dir: Directory the PNGs are written to (created on first use).
        policy: Size, resolution and palette.
    """

    def __init__(self, assets_dir: Path, policy: ReportPolicy) -> None:
        self._dir = assets_dir
        self._policy = policy

    def write(self, spec: ChartSpec) -> str:
        """Draw ``spec`` and return the file name (relative to the assets directory).

        Raises:
            ChartError: matplotlib failed, or the file could not be written.
        """
        name = chart_filename(spec)
        target = self._dir / name
        if target.is_file():
            return name
        try:
            self._draw(spec, target)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ChartError(f"could not draw chart {spec.title!r}: {exc}") from exc
        return name

    def _draw(self, spec: ChartSpec, target: Path) -> None:
        from matplotlib.figure import Figure

        cfg = self._policy.chart
        fig = Figure(figsize=(cfg.width_in, cfg.height_in), dpi=cfg.dpi)
        ax = fig.subplots()
        labels = list(spec.x_labels)
        count = len(spec.series)
        width = 0.8 / count
        for index, series in enumerate(spec.series):
            colour = cfg.palette[index % len(cfg.palette)]
            values = [float(v) for v in series.values]
            if spec.kind == "bar":
                offsets = [i + (index - (count - 1) / 2) * width for i in range(len(labels))]
                ax.bar(offsets, values, width=width, label=series.name, color=colour)
            else:
                ax.plot(range(len(labels)), values, marker="o", label=series.name, color=colour)
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, rotation=0 if len(labels) <= 6 else 45, ha="center")
        ax.set_title(spec.title, fontsize=11)
        if spec.y_label:
            ax.set_ylabel(spec.y_label)
        ax.grid(axis="y", alpha=0.3)
        if count > 1:
            ax.legend(frameon=False)
        fig.tight_layout()
        self._dir.mkdir(parents=True, exist_ok=True)
        fig.savefig(target, format="png", metadata=_PNG_METADATA)
