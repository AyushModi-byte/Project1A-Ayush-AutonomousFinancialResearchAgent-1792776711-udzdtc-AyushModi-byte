"""Policy for the long-term memory service, from ``config/recall.yaml`` and ``config/ttl.yaml``.

Two clocks decide whether memory may stand in for a call (ADR-067):

* the **record's retention** (``config/memory.yaml``: a news item is hard-stale after 7 days) says
  whether the record is still current evidence at all;
* the **freshness of a substitute** (this module, joined to ``config/ttl.yaml``) says whether the
  record is young enough to replace a *call*: no older than the tool result the cache would have
  served. "Memory instead of the API" therefore never serves older data than "cache instead of the
  API" would, and the cache's lifetimes stay the single source for those numbers.

A source type with no cache class here is not substitutable, and a class that ``ttl.yaml`` maps to
``null`` (never cache) is not either: a typo or a gap fails closed, not open.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import TtlConfig, load_ttl_config, project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import DocType
from ara.models.memory import MemoryRecord

__all__ = [
    "BriefPolicy",
    "FreshnessVerdict",
    "PlanPolicy",
    "RecallPolicy",
    "SubstitutionPolicy",
    "SubstitutionRule",
    "WriteRules",
    "load_recall_policy",
]


class PlanPolicy(AraModel):
    """Recall at planning time."""

    top_k_per_query: int = Field(ge=1, le=20)
    max_topics_per_entity: int = Field(ge=1, le=20)
    topics_by_query_type: dict[str, tuple[str, ...]]
    metric_topic: str


class BriefPolicy(AraModel):
    """Recall for a request about earlier research: per company, per topic."""

    top_k_per_topic: int = Field(default=3, ge=1, le=20)
    max_records_per_company: int = Field(default=10, ge=1, le=50)
    topics: tuple[str, ...] = ()


class SubstitutionRule(AraModel):
    """How one tool's arguments become a metadata filter (and what must be present)."""

    ticker_arg: str
    doc_type: str | None = None
    doc_type_arg: str | None = None
    allowed_doc_types: tuple[str, ...] = ()
    required_args: tuple[str, ...] = ()
    fiscal_label: str | None = None
    section_keys: dict[str, str] = Field(default_factory=dict)
    query: str
    min_hits: int = Field(default=1, ge=1)
    must_include_scope: str | None = None
    """A scope (``Evidence.scope``) at least one kept passage must carry; a stored profile with no
    officer records must not stand in for a call whose step asks for executives."""

    @model_validator(mode="after")
    def _check(self) -> SubstitutionRule:
        if (self.doc_type is None) == (self.doc_type_arg is None):
            raise ValueError(
                "a rule names its source type with exactly one of doc_type / doc_type_arg"
            )
        if self.doc_type_arg is not None and not self.allowed_doc_types:
            raise ValueError("doc_type_arg needs allowed_doc_types")
        for name in (*self.allowed_doc_types, *([self.doc_type] if self.doc_type else [])):
            DocType(name)  # a misspelt source type fails at load, not at the first lookup
        return self


class SubstitutionPolicy(AraModel):
    """Whether, and for which tools, memory may replace a call."""

    min_effective_confidence: float = Field(ge=0.0, le=1.0)
    top_k: int = Field(ge=1, le=50)
    freshness_cache_class: dict[str, str | None]
    tools: dict[str, SubstitutionRule]


class WriteRules(AraModel):
    """Write-side rules."""

    tier_confidence_ceiling: dict[int, float]
    content_max_chars: int = Field(ge=200, le=20000)

    @model_validator(mode="after")
    def _all_tiers(self) -> WriteRules:
        if set(self.tier_confidence_ceiling) != {1, 2, 3, 4, 5}:
            raise ValueError("tier_confidence_ceiling needs exactly the tiers 1-5")
        if any(not 0.0 <= v <= 1.0 for v in self.tier_confidence_ceiling.values()):
            raise ValueError("tier_confidence_ceiling values must be within 0-1")
        return self


class FreshnessVerdict(AraModel):
    """Whether a record may replace a call, and why not when it may not."""

    ok: bool
    reason: str | None = None
    age_seconds: float = Field(ge=0.0)
    ttl_seconds: int | None = None


class RecallPolicy(AraModel):
    """The whole service policy, joined to the cache lifetimes."""

    version: int
    plan: PlanPolicy
    brief: BriefPolicy = Field(default_factory=BriefPolicy)
    substitution: SubstitutionPolicy
    write: WriteRules
    cache_ttl_seconds: dict[str, int | None] = Field(default_factory=dict)
    """Resolved lifetime in seconds per source type (``None``: never substitutable)."""

    def freshness(self, record: MemoryRecord, now: datetime) -> FreshnessVerdict:
        """Return whether ``record`` is young enough to replace a call to its source.

        Age is measured from when the record was *written* (the fetch it came from), not from the
        date of the document: a 10-K filed a year ago and fetched yesterday is as fresh as the
        cache would have kept it.
        """
        age = max(0.0, (now - record.created_at).total_seconds())
        key = record.source_type.value
        if key not in self.cache_ttl_seconds:
            return FreshnessVerdict(
                ok=False, reason=f"no freshness rule for source type {key!r}", age_seconds=age
            )
        ttl = self.cache_ttl_seconds[key]
        if ttl is None:
            return FreshnessVerdict(
                ok=False, reason=f"{key} results are never reused (recomputed)", age_seconds=age
            )
        if record.is_stale(now):
            return FreshnessVerdict(
                ok=False,
                reason=f"the record is past its {key} retention lifetime",
                age_seconds=age,
                ttl_seconds=ttl,
            )
        if age > ttl:
            return FreshnessVerdict(
                ok=False,
                reason=f"written {_human(timedelta(seconds=age))} ago; a {key} result is reused "
                f"for at most {_human(timedelta(seconds=ttl))}",
                age_seconds=age,
                ttl_seconds=ttl,
            )
        return FreshnessVerdict(ok=True, age_seconds=age, ttl_seconds=ttl)


def _human(delta: timedelta) -> str:
    hours = delta.total_seconds() / 3600.0
    return f"{hours:.1f} h" if hours < 48 else f"{hours / 24.0:.1f} d"


def _read(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"path": str(path)}) from exc


def load_recall_policy(
    config_dir: Path | None = None, ttl: TtlConfig | None = None
) -> RecallPolicy:
    """Load ``recall.yaml`` and resolve each source type's lifetime from ``ttl.yaml``.

    Args:
        config_dir: Directory holding the files; defaults to the repository's ``config``.
        ttl: Already-loaded cache lifetimes (tests inject their own).

    Raises:
        ara.errors.ConfigError: A file is missing or invalid, or a source type names a cache class
            that ``ttl.yaml`` does not define (a typo would otherwise fall back to the default
            lifetime and quietly lengthen it).
    """
    directory = config_dir or project_root() / "config"
    raw = _read(directory / "recall.yaml")
    if not isinstance(raw, dict):
        raise ConfigError(f"{directory}/recall.yaml must be a mapping")
    lifetimes = ttl or load_ttl_config(directory)
    try:
        policy = RecallPolicy.model_validate(
            {
                "version": raw["version"],
                "plan": raw["plan"],
                "brief": raw.get("brief", {}),
                "substitution": raw["substitution"],
                "write": raw["write"],
            }
        )
    except (ValidationError, KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"invalid recall policy in {directory}: {exc}") from exc
    resolved: dict[str, int | None] = {}
    for source_type, cache_class in policy.substitution.freshness_cache_class.items():
        if cache_class is None:
            resolved[source_type] = None
        elif cache_class not in lifetimes.ttl_seconds:
            raise ConfigError(
                f"recall.yaml maps {source_type!r} to cache class {cache_class!r}, which "
                "ttl.yaml does not define",
                context={"source_type": source_type, "cache_class": cache_class},
            )
        else:
            resolved[source_type] = lifetimes.ttl_seconds[cache_class]
    return policy.model_copy(update={"cache_ttl_seconds": resolved})
