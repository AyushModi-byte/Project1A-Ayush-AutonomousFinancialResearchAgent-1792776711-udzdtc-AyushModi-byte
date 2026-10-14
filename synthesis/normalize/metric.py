"""The canonical metric registry: which financial concept a name refers to (P27; SYN-006).

Evidence is grouped by (entity, metric, period), so two records can only corroborate or contradict
one another if they carry the same canonical name. This module owns that mapping: a registry built
from ``config/metrics_registry.yaml`` that resolves what a provider field, an XBRL tag or a phrase
in a filing calls a thing - ``netSales``, ``RevenueFromContractWithCustomerExcludingAssessedTax``,
"Total net sales" - to one name (``Revenue``), plus whether it is a GAAP line item.

Three behaviours are deliberate:

* **No guessing.** An unknown name resolves to ``unknown`` and a name that could mean two metrics
  ("EPS": basic or diluted?) to ``ambiguous``; neither is mapped to the nearest candidate. The
  caller reports the count, which is how a missing alias gets noticed.
* **Qualifiers change the basis, not the metric.** "Adjusted EBITDA" and "non-GAAP operating
  income" are the same metrics on a non-GAAP basis; comparing them to the GAAP figure is a
  definition difference, not a disagreement (Blueprint §8), so the basis travels with the match.
* **Prose search is conservative.** A lone "assets" or "cash" in a sentence is too often something
  else, so only phrases, acronyms and a short allow-list of single words are searched for in text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.errors import ConfigError
from ara.models.enums import Unit
from synthesis.normalize.config import read_yaml

__all__ = [
    "MetricDef",
    "MetricHit",
    "MetricLookup",
    "MetricRegistry",
    "alias_key",
    "load_metric_registry",
]

REGISTRY_FILE: Final[str] = "metrics_registry.yaml"
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_INNER_CAPITAL = re.compile(r"[a-z][A-Z]")
_UNIT_BY_NAME: Final[dict[str, Unit]] = {
    "currency": Unit.CURRENCY,
    "per_share": Unit.PER_SHARE,
    "shares": Unit.SHARES,
    "ratio": Unit.RATIO,
    "count": Unit.COUNT,
}


def alias_key(text: str) -> str:
    """Return the comparison form of a name: lower case, letters and digits only."""
    return _NON_ALNUM.sub("", text.lower())


class MetricDef(BaseModel):
    """One canonical metric."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=80)
    statement: Literal["income", "balance", "cashflow", "ratios", "profile"]
    unit: Literal["currency", "per_share", "shares", "ratio", "count"]
    gaap: bool | None
    instant: bool = False
    aliases: tuple[str, ...] = Field(min_length=1)
    fields: tuple[str, ...] = ()
    """Source-field identifiers matched only where a source field is named (:meth:`resolve_field`),
    never in prose: FMP's ``eps`` is basic EPS in a payload, but "EPS" in prose is ambiguous."""

    @property
    def unit_kind(self) -> Unit:
        """The :class:`~ara.models.enums.Unit` this metric is measured in."""
        return _UNIT_BY_NAME[self.unit]


class _Qualifiers(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    non_gaap: tuple[str, ...]
    gaap: tuple[str, ...]


class _Registry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    qualifiers: _Qualifiers
    ambiguous: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    single_word_prose: tuple[str, ...] = ()
    metrics: tuple[MetricDef, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> _Registry:
        names = [m.name for m in self.metrics]
        if len(set(names)) != len(names):
            raise ValueError("a metric name is listed twice")
        owner: dict[str, str] = {}
        field_owner: dict[str, str] = {}
        for metric in self.metrics:
            for field in metric.fields:
                if field_owner.setdefault(alias_key(field), metric.name) != metric.name:
                    raise ValueError(f"field {field!r} belongs to two metrics")
            for alias in (metric.name, *metric.aliases):
                key = alias_key(alias)
                if not key:
                    raise ValueError(f"alias {alias!r} of {metric.name} has no letters or digits")
                if owner.setdefault(key, metric.name) != metric.name:
                    raise ValueError(
                        f"alias {alias!r} belongs to both {owner[key]} and {metric.name}"
                    )
        for phrase, candidates in self.ambiguous.items():
            if alias_key(phrase) in owner:
                raise ValueError(f"{phrase!r} is both an alias and listed as ambiguous")
            unknown = [c for c in candidates if c not in names]
            if len(candidates) < 2 or unknown:
                raise ValueError(f"ambiguous entry {phrase!r} needs two known metrics: {unknown}")
        return self


@dataclass(frozen=True, slots=True)
class MetricLookup:
    """The outcome of resolving one name."""

    status: Literal["matched", "ambiguous", "unknown"]
    metric: MetricDef | None = None
    gaap_basis: bool | None = None
    """The basis to record: the metric's own, overridden by a qualifier in the name."""
    qualified: bool = False
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MetricHit:
    """A metric mentioned in a piece of text."""

    lookup: MetricLookup
    start: int
    end: int
    text: str


def _phrase_regex(phrase: str) -> re.Pattern[str]:
    """A case-insensitive pattern for ``phrase`` in which spaces and hyphens are interchangeable."""
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", phrase.strip()) if p]
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-]+".join(parts) + r"(?![A-Za-z0-9])", re.I)


class MetricRegistry:
    """Resolve names to canonical metrics, and find metric mentions in text."""

    def __init__(self, spec: _Registry) -> None:
        self._metrics = {m.name: m for m in spec.metrics}
        # A metric's own canonical name always resolves to it, whether or not it is also listed.
        self._by_key = {alias_key(a): m for m in spec.metrics for a in (m.name, *m.aliases)}
        self._by_field = {alias_key(f): m for m in spec.metrics for f in m.fields}
        self._ambiguous = {alias_key(k): v for k, v in spec.ambiguous.items()}
        self._non_gaap = tuple(_phrase_regex(q) for q in spec.qualifiers.non_gaap)
        self._gaap = tuple(_phrase_regex(q) for q in spec.qualifiers.gaap)
        prose = {alias_key(w) for w in spec.single_word_prose}
        searchable: list[tuple[str, MetricDef | None, tuple[str, ...]]] = [
            (alias, metric, ())
            for metric in spec.metrics
            for alias in metric.aliases
            if self._is_prose_alias(alias, prose)
        ]
        searchable += [(phrase, None, c) for phrase, c in spec.ambiguous.items()]
        # Longest first, so "net cash provided by operating activities" beats "cash".
        searchable.sort(key=lambda item: -len(item[0]))
        self._prose = tuple((_phrase_regex(a), m, c) for a, m, c in searchable)

    @staticmethod
    def _is_prose_alias(alias: str, single_words: set[str]) -> bool:
        if re.search(r"[\s\-&/]", alias) or (alias.isupper() and len(alias) >= 2):
            return True
        if _INNER_CAPITAL.search(alias):
            return False  # camelCase / PascalCase: a provider field or a taxonomy tag
        return alias_key(alias) in single_words

    @property
    def names(self) -> tuple[str, ...]:
        """Every canonical metric name."""
        return tuple(self._metrics)

    def get(self, name: str) -> MetricDef | None:
        """Return the metric called ``name`` exactly, or None."""
        return self._metrics.get(name)

    def resolve_field(self, raw: str) -> MetricLookup:
        """Resolve a *source field* (an XBRL tag, an API field name) to a canonical metric.

        Tries the field identifiers first, then everything :meth:`resolve` knows. Use this where a
        source named a field; use :meth:`resolve` for prose, where "EPS" is ambiguous.
        """
        metric = self._by_field.get(alias_key(raw))
        if metric is not None:
            return MetricLookup("matched", metric, gaap_basis=metric.gaap)
        return self.resolve(raw)

    def resolve(self, raw: str) -> MetricLookup:
        """Resolve a phrase (or a provider field) to a canonical metric.

        The whole string is tried first (so ``Revenues`` and ``netSales`` resolve as they are), then
        again with any GAAP / non-GAAP qualifier removed.
        """
        found = self._lookup(raw)
        if found is not None:
            return self._with_basis(found, None)
        stripped, basis = self._split_qualifiers(raw)
        if basis is not None:
            found = self._lookup(stripped)
            if found is not None:
                return self._with_basis(found, basis)
        return MetricLookup("unknown")

    def _lookup(self, text: str) -> MetricLookup | None:
        key = alias_key(text)
        if key in self._by_key:
            return MetricLookup("matched", self._by_key[key])
        if key in self._ambiguous:
            return MetricLookup("ambiguous", candidates=self._ambiguous[key])
        return None

    @staticmethod
    def _with_basis(found: MetricLookup, basis: bool | None) -> MetricLookup:
        if found.metric is None:
            return found
        return MetricLookup(
            "matched",
            found.metric,
            gaap_basis=found.metric.gaap if basis is None else basis,
            qualified=basis is not None,
        )

    def _split_qualifiers(self, raw: str) -> tuple[str, bool | None]:
        """Remove GAAP / non-GAAP words from ``raw``; return the rest and the basis they state."""
        text, basis = raw, None
        for pattern in self._non_gaap:
            if pattern.search(text):
                text, basis = pattern.sub(" ", text), False
        if basis is None:
            for pattern in self._gaap:
                if pattern.search(text):
                    text, basis = pattern.sub(" ", text), True
        return " ".join(text.split()), basis

    def find_in_text(self, text: str) -> list[MetricHit]:
        """Return the metrics mentioned in ``text``, in order of appearance.

        Overlapping mentions are resolved in favour of the longer one, so a sentence about "net cash
        provided by operating activities" yields one ``OperatingCashFlow`` hit, not also ``Cash``.
        A qualifier just before a mention ("adjusted", "non-GAAP") is applied to it.
        """
        taken: list[tuple[int, int]] = []
        hits: list[MetricHit] = []
        for pattern, metric, candidates in self._prose:
            for match in pattern.finditer(text):
                span = (match.start(), match.end())
                if any(span[0] < hi and lo < span[1] for lo, hi in taken):
                    continue
                taken.append(span)
                hits.append(self._hit(text, match, metric, candidates))
        return sorted(hits, key=lambda h: h.start)

    def _hit(
        self,
        text: str,
        match: re.Match[str],
        metric: MetricDef | None,
        candidates: tuple[str, ...],
    ) -> MetricHit:
        start, end, shown = match.start(), match.end(), match.group(0)
        if metric is None:
            return MetricHit(MetricLookup("ambiguous", candidates=candidates), start, end, shown)
        _, basis = self._split_qualifiers(text[max(0, start - 24) : start])
        lookup = self._with_basis(MetricLookup("matched", metric), basis)
        return MetricHit(lookup, start, end, shown)


@lru_cache(maxsize=4)
def _load(config_dir: str | None) -> MetricRegistry:
    raw = read_yaml(REGISTRY_FILE, Path(config_dir) if config_dir else None)
    try:
        return MetricRegistry(_Registry.model_validate(raw))
    except ValidationError as exc:
        raise ConfigError(
            f"config/{REGISTRY_FILE} is invalid: {exc}", context={"file": REGISTRY_FILE}
        ) from exc


def load_metric_registry(config_dir: Path | None = None) -> MetricRegistry:
    """Load and validate ``config/metrics_registry.yaml`` (cached per directory).

    Raises:
        ara.errors.ConfigError: The file is missing, malformed, or two metrics share an alias.
    """
    return _load(str(config_dir) if config_dir else None)
