"""Turning a claim into a checkable assertion: a model proposes, deterministic validators decide.

The model reads the sentence and fills a :class:`WireClaim`. It is not trusted. Every field that
the comparison depends on is re-derived or re-checked here:

* the **figure** must literally appear in the claim text, at the scale the model said (a model that
  turns "$245.1 million" into 245.1 billion is caught by arithmetic, not by trust);
* the **metric** must be a canonical name ARA-1's data tools actually serve, and its unit must fit
  the figure (a percentage is not a revenue);
* the **period** must be stated - a claim with no fiscal period is rejected rather than defaulted,
  because guessing the period is the temporal error this tool exists to catch;
* the **ticker** the caller supplied overrides the model's, so a claim cannot drift to another
  company.

A claim that fails any check raises :class:`ClaimRejectedError`, which the tool reports as the
verdict ``unparseable_claim`` with the reason. Nothing here guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ara.errors import DataQualityError
from ara.models.enums import SCALE_FACTORS, Scale, Unit
from ara.models.primitives import TICKER_RE
from tools.fc_models import Assertion
from tools.fin_metrics import METRICS, RATIO_METRICS
from tools.fin_models import StatementType

__all__ = [
    "METRIC_CATALOG",
    "CheckableClaim",
    "ClaimParser",
    "ClaimRejectedError",
    "LlmClaimParser",
    "NumberToken",
    "NumericClaim",
    "QualitativeClaim",
    "WireClaim",
    "extract_numbers",
    "validate_claim",
]

MIN_YEAR: Final = 1990
_LOSS_WORDS: Final = re.compile(r"\b(loss|losses|negative|deficit|outflow|burn)\b", re.IGNORECASE)
_WORD_FACTOR: Final[dict[str, Decimal]] = {
    "trillion": Decimal(10**12),
    "billion": Decimal(10**9),
    "bn": Decimal(10**9),
    "b": Decimal(10**9),
    "million": Decimal(10**6),
    "mm": Decimal(10**6),
    "m": Decimal(10**6),
    "thousand": Decimal(10**3),
    "k": Decimal(10**3),
}
_NUMBER: Final = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?"
    r"(?:\s*(?P<word>trillion|billion|million|thousand|bn|mm|b|m|k|percent|per\s?cent)\b"
    r"|\s*(?P<pct>%))?",
    re.IGNORECASE,
)
_PERCENT_WORDS: Final = frozenset({"%", "percent", "per cent"})


class ClaimRejectedError(DataQualityError):
    """The claim cannot be turned into a checkable assertion; the message says why."""


class WireClaim(BaseModel):
    """What the model returns for a claim (untrusted; see :func:`validate_claim`)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["numeric", "qualitative"]
    ticker: str | None = Field(default=None, description="Stock ticker of the company, if known.")
    company: str | None = Field(default=None, description="Company name as written.")
    metric: str | None = Field(default=None, description="One canonical metric name.")
    fiscal_year: int | None = Field(default=None, description="Fiscal year the figure is for.")
    quarter: int | None = Field(default=None, ge=1, le=4, description="Fiscal quarter, if any.")
    value: Decimal | None = Field(default=None, description="The number exactly as written.")
    scale: Scale = Field(default=Scale.UNITS, description="Scale word written next to the number.")
    unit: Literal["currency", "percent", "ratio", "per_share", "shares", "count"] | None = None
    currency: str | None = Field(default=None, description="ISO 4217 code, e.g. USD.")
    is_negative: bool = Field(default=False, description="The claim states a loss or deficit.")


class ClaimParser(Protocol):
    """Anything that can propose a :class:`WireClaim` for a sentence."""

    async def parse(self, claim: str, metrics: tuple[str, ...]) -> WireClaim:
        """Return the model's reading of ``claim``; it is validated by the caller."""
        ...


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """A canonical metric ``fact_checker`` can verify and where its numbers come from."""

    name: str
    statement: StatementType
    unit: Unit


def _catalog() -> dict[str, MetricSpec]:
    specs = {m.name: MetricSpec(m.name, m.statement, m.unit) for m in METRICS}
    specs.update({n: MetricSpec(n, "ratios", Unit.RATIO) for n in RATIO_METRICS})
    return specs


#: Every metric the numeric path can check, by canonical name.
METRIC_CATALOG: Final[dict[str, MetricSpec]] = _catalog()
_COMPATIBLE: Final[dict[str, frozenset[Unit]]] = {
    "currency": frozenset({Unit.CURRENCY}),
    "per_share": frozenset({Unit.PER_SHARE}),
    "shares": frozenset({Unit.SHARES}),
    "count": frozenset({Unit.SHARES, Unit.COUNT}),
    "percent": frozenset({Unit.RATIO}),
    "ratio": frozenset({Unit.RATIO}),
}


@dataclass(frozen=True, slots=True)
class NumberToken:
    """A number found in the claim text, in base units."""

    base_value: Decimal
    halfwidth: Decimal
    is_percent: bool


def extract_numbers(text: str) -> list[NumberToken]:
    """Return every number in ``text`` with the precision it was written to.

    ``$1.2 billion`` is 1 200 000 000 with a half-width of 50 000 000: the claim is only precise to
    the last digit it wrote, which is what lets the comparison accept a rounded figure.
    """
    tokens: list[NumberToken] = []
    for match in _NUMBER.finditer(text):
        word = (match.group("word") or ("%" if match.group("pct") else "")).lower()
        word = re.sub(r"\s+", " ", word)
        decimals = len(match.group("dec") or "")
        number = Decimal(match.group("num").replace(",", "") + "." + (match.group("dec") or "0"))
        is_percent = word in _PERCENT_WORDS
        factor = Decimal(1) if is_percent else _WORD_FACTOR.get(word, Decimal(1))
        tokens.append(
            NumberToken(
                base_value=number * factor,
                halfwidth=Decimal(5) * Decimal(10) ** (-decimals - 1) * factor,
                is_percent=is_percent,
            )
        )
    return tokens


@dataclass(frozen=True, slots=True)
class NumericClaim:
    """A numeric claim the deterministic validators accepted."""

    ticker: str
    company: str | None
    metric: MetricSpec
    fiscal_year: int
    quarter: int | None
    value: Decimal
    halfwidth: Decimal
    currency: str | None

    @property
    def period_label(self) -> str:
        """Return the canonical fiscal label, e.g. ``FY2024Q3``."""
        return f"FY{self.fiscal_year}" + (f"Q{self.quarter}" if self.quarter else "")

    def assertion(self) -> Assertion:
        """Return the public description of what was understood."""
        halfwidth_pct = (
            (self.halfwidth / abs(self.value) * 100).quantize(Decimal("0.0001"))
            if self.value
            else None
        )
        return Assertion(
            kind="numeric",
            ticker=self.ticker,
            metric=self.metric.name,
            period_label=self.period_label,
            claimed_value=self.value,
            unit=self.metric.unit.value,
            currency=self.currency,
            rounding_halfwidth_pct=halfwidth_pct,
        )


@dataclass(frozen=True, slots=True)
class QualitativeClaim:
    """A claim with no single measurable figure; judged by entailment."""

    ticker: str | None
    company: str | None

    def assertion(self) -> Assertion:
        """Return the public description of what was understood."""
        return Assertion(kind="qualitative", ticker=self.ticker)


CheckableClaim = NumericClaim | QualitativeClaim


def _ticker(wire: WireClaim, hint: str | None) -> str | None:
    chosen = (hint or wire.ticker or "").strip().upper()
    if not chosen:
        return None
    if not TICKER_RE.match(chosen):
        raise ClaimRejectedError(f"{chosen!r} is not a valid ticker symbol")
    return chosen


def _currency(wire: WireClaim, text: str) -> str:
    if wire.currency:
        code = wire.currency.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", code):
            raise ClaimRejectedError(f"{wire.currency!r} is not an ISO 4217 currency code")
        return code
    if "$" in text:
        return "USD"
    raise ClaimRejectedError("the claim states a money amount but no currency; name it (e.g. USD)")


def _figure(wire: WireClaim, text: str) -> tuple[Decimal, Decimal, Unit]:
    """Return the claimed value and rounding half-width in comparison units, and the unit."""
    if wire.value is None or wire.unit is None:
        raise ClaimRejectedError("a numeric claim must state a figure and its unit")
    is_percent = wire.unit == "percent"
    wanted = wire.value if is_percent else wire.value * SCALE_FACTORS[wire.scale]
    matches = [
        t for t in extract_numbers(text) if t.base_value == wanted and t.is_percent == is_percent
    ]
    if not matches:
        raise ClaimRejectedError(
            f"the figure {wire.value} ({wire.scale.value}, {wire.unit}) does not appear in the "
            "claim text at that scale; refusing to check a number the sentence does not contain"
        )
    token = max(matches, key=lambda t: t.halfwidth)
    sign = -1 if wire.is_negative else 1
    if wire.is_negative and not _LOSS_WORDS.search(text):
        raise ClaimRejectedError(
            "the claim is marked negative but never says loss, deficit or negative"
        )
    value, halfwidth = token.base_value * sign, token.halfwidth
    if is_percent:
        value, halfwidth = value / 100, halfwidth / 100
    return value, halfwidth, Unit.RATIO if wire.unit in {"percent", "ratio"} else Unit(wire.unit)


def validate_claim(
    claim: str, wire: WireClaim, *, today: date, ticker_hint: str | None = None
) -> CheckableClaim:
    """Check the model's reading of ``claim`` and return it as a :class:`CheckableClaim`.

    Raises:
        ClaimRejectedError: Any field the comparison depends on fails its deterministic check.
    """
    ticker = _ticker(wire, ticker_hint)
    if wire.kind == "qualitative":
        if ticker is None and not wire.company:
            raise ClaimRejectedError("name the company the claim is about")
        return QualitativeClaim(ticker, wire.company)
    if ticker is None:
        raise ClaimRejectedError("name the company (ticker) the figure belongs to")
    spec = _match_metric(wire.metric)
    if wire.fiscal_year is None:
        raise ClaimRejectedError(
            "the claim states no fiscal period; a figure without its period cannot be checked "
            "and ARA-1 will not guess one"
        )
    if not MIN_YEAR <= wire.fiscal_year <= today.year + 1:
        raise ClaimRejectedError(
            f"fiscal year {wire.fiscal_year} is outside {MIN_YEAR}-{today.year + 1}"
        )
    value, halfwidth, unit = _figure(wire, claim)
    if spec.unit not in _COMPATIBLE[wire.unit or ""]:
        raise ClaimRejectedError(
            f"{spec.name} is a {spec.unit.value} metric but the claim gives a {wire.unit} figure"
        )
    currency = _currency(wire, claim) if unit in {Unit.CURRENCY, Unit.PER_SHARE} else None
    return NumericClaim(
        ticker, wire.company, spec, wire.fiscal_year, wire.quarter, value, halfwidth, currency
    )


def _match_metric(name: str | None) -> MetricSpec:
    if not name:
        raise ClaimRejectedError("the claim names no financial metric")
    lowered = {key.lower(): spec for key, spec in METRIC_CATALOG.items()}
    spec = lowered.get(name.replace(" ", "").lower())
    if spec is None:
        raise ClaimRejectedError(
            f"{name!r} is not a metric ARA-1 can verify; supported: {', '.join(METRIC_CATALOG)}"
        )
    return spec


_SYSTEM: Final = (
    "You read one financial claim and describe it as JSON. Copy the number exactly as written and "
    "put the scale word beside it in `scale` (units, thousands, millions, billions); a percentage "
    "is unit `percent` with the number as written. Choose `metric` only from the list given; use "
    "null if none fits. Give fiscal_year only if the claim states a period, never infer one. Use "
    "kind `qualitative` when the claim asserts no single measurable figure. Never compute or "
    "correct anything."
)


class LlmClaimParser:
    """Reads a claim with a model routed for the ``extract`` task.

    Args:
        router: An :class:`agent.llm.router.LLMRouter` (or anything with its ``generate_model``).
    """

    def __init__(self, router: object) -> None:
        self._router = router

    async def parse(self, claim: str, metrics: tuple[str, ...]) -> WireClaim:
        """Ask the model; the result is untrusted until :func:`validate_claim` has checked it."""
        prompt = f"Metrics: {', '.join(metrics)}\n\nCLAIM:\n{claim}"
        result = await self._router.generate_model(  # type: ignore[attr-defined]
            "extract", prompt, WireClaim, system=_SYSTEM, max_output_tokens=400
        )
        wire: WireClaim = result.value
        return wire
