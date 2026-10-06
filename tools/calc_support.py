"""Working state and input validation shared by every formula (T12).

Two things live here, both in service of "never a silent wrong number":

* :class:`Calc` - the working state of one calculation: normalised operands, parameters, the
  ordered :class:`~ara.models.synthesis.CalcStep` trail and the warnings. A formula reads operands
  through it and records each intermediate value through :meth:`Calc.step`, so the trail is a
  by-product of the arithmetic rather than a second description of it that could drift.
* :func:`bind` - turns caller-supplied :class:`~tools.calc_models.CalcInput` objects into
  normalised ``Decimal`` operands, after checking names, units, currencies and periods.

Arithmetic runs in a 34-digit decimal context with ``InvalidOperation``, ``DivisionByZero`` and
``Overflow`` trapped, so a bad operation raises instead of producing NaN or infinity. The context
is entered once, by the caller, with :func:`decimal_context` - there is no module-level mutation.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Literal

from ara.errors import CalcError
from ara.models.enums import Scale, Unit
from ara.models.primitives import Period
from ara.models.synthesis import CalcStep
from tools.calc_models import CalcInput, CalcParams

__all__ = [
    "Bound",
    "Calc",
    "InputSpec",
    "Outcome",
    "PrecisionPolicy",
    "bind",
    "decimal_context",
    "fmt",
    "round_result",
]

Kind = Literal["money", "per_share", "shares", "fraction", "any"]
Alignment = Literal["none", "same_flow", "same_end", "yoy", "qoq", "returns"]

SCALE_FACTOR: dict[Scale, Decimal] = {
    Scale.UNITS: Decimal(1),
    Scale.THOUSANDS: Decimal(1000),
    Scale.MILLIONS: Decimal(1_000_000),
    Scale.BILLIONS: Decimal(1_000_000_000),
}
_UNSCALED = frozenset({Unit.PERCENT, Unit.RATIO, Unit.BASIS_POINTS})
_KIND_UNITS: dict[Kind, frozenset[Unit]] = {
    "money": frozenset({Unit.CURRENCY}),
    "per_share": frozenset({Unit.PER_SHARE}),
    "shares": frozenset({Unit.SHARES}),
    "fraction": frozenset({Unit.RATIO, Unit.PERCENT}),
    "any": frozenset(Unit),
}
_HUNDRED = Decimal(100)
_STEP_TEXT_MAX = 300


class PrecisionPolicy:
    """Numeric policy: working precision and how many places a result keeps."""

    PRECISION = 34
    RESULT_PLACES = 12
    DISPLAY_PLACES = 10
    #: A sum or difference of two reported figures is exact; only quotients and powers are rounded.
    MAX_ABS = Decimal("1e21")


_CONTEXT = Context(
    prec=PrecisionPolicy.PRECISION,
    rounding=ROUND_HALF_EVEN,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


@contextmanager
def decimal_context() -> Iterator[None]:
    """Run the enclosed arithmetic in the engine's trapped 34-digit context."""
    with localcontext(_CONTEXT):
        yield


def round_result(value: Decimal) -> Decimal:
    """Round a result to 12 decimal places; exact values (sums, differences) are untouched."""
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -PrecisionPolicy.RESULT_PLACES:
        return value.quantize(Decimal(1).scaleb(-PrecisionPolicy.RESULT_PLACES))
    return value


def fmt(value: Decimal) -> str:
    """Return a short plain-text rendering of ``value`` for a step expression."""
    text = format(value, "f")
    if "." in text:
        whole, frac = text.split(".", 1)
        text = f"{whole}.{frac[: PrecisionPolicy.DISPLAY_PLACES]}".rstrip("0").rstrip(".")
    return text or "0"


class Calc:
    """Operands, parameters and the audit trail of one calculation.

    Args:
        values: Normalised operands by name (money in base units, ratios as fractions).
        params: The caller's selectors and assumptions.
        unit: The unit of the supplied operands; statistics keep it.
    """

    def __init__(
        self, values: Mapping[str, Decimal], params: CalcParams, unit: Unit = Unit.RATIO
    ) -> None:
        self.values = dict(values)
        self.params = params
        self.result_unit = unit
        self.steps: list[CalcStep] = []
        self.warnings: list[str] = []
        self.assumptions: list[str] = []

    def has(self, name: str) -> bool:
        """Return True when operand ``name`` was supplied."""
        return name in self.values

    def v(self, name: str) -> Decimal:
        """Return operand ``name``; raise :class:`CalcError` when it is absent."""
        try:
            return self.values[name]
        except KeyError:
            raise CalcError(
                f"input {name!r} is required for this calculation and was not supplied",
                context={"missing": name},
            ) from None

    def positive(self, name: str, why: str) -> Decimal:
        """Return operand ``name``, requiring it to be strictly positive."""
        value = self.v(name)
        if value <= 0:
            raise CalcError(
                f"{name} must be greater than zero ({why}); got {fmt(value)}",
                context={"input": name},
            )
        return value

    def non_negative(self, name: str, why: str) -> Decimal:
        """Return operand ``name``, requiring it to be zero or more."""
        value = self.v(name)
        if value < 0:
            raise CalcError(
                f"{name} must not be negative ({why}); got {fmt(value)}", context={"input": name}
            )
        return value

    def step(self, description: str, expression: str, value: Decimal) -> Decimal:
        """Record an intermediate value and return it, so a formula can chain on it."""
        self.steps.append(
            CalcStep(
                description=description[:_STEP_TEXT_MAX],
                expression=expression[:_STEP_TEXT_MAX],
                value=round_result(value),
            )
        )
        return value

    def warn(self, text: str) -> None:
        """Record a condition the reader should know about."""
        if text not in self.warnings:
            self.warnings.append(text)

    def assume(self, text: str) -> None:
        """Record a stated assumption."""
        self.assumptions.append(text)

    def decimal_param(self, name: str) -> Decimal:
        """Return a required numeric parameter; raise :class:`CalcError` when it is not set."""
        value = self.param(name)
        if not isinstance(value, Decimal):  # pragma: no cover - the params model types these
            raise CalcError(f"parameter {name!r} must be a number")
        return value

    def param(self, name: str) -> object:
        """Return a required parameter; raise :class:`CalcError` when it is not set."""
        value = getattr(self.params, name)
        if value is None:
            raise CalcError(
                f"parameter {name!r} is required for this calculation and was not supplied",
                context={"missing_param": name},
            )
        return value


@dataclass(frozen=True)
class Outcome:
    """What a formula returns: the value, what it measures, and which documented formula it was.

    Args:
        value: The result. A currency result is in base units; the engine applies the scale.
        unit: What the value measures.
        formula_id: Key into ``tools/formulas.yaml``, which supplies the record's formula text.
    """

    value: Decimal
    unit: Unit
    formula_id: str


@dataclass(frozen=True)
class InputSpec:
    """One named operand of a formula: what unit family it must be, and whether it is optional."""

    name: str
    kind: Kind
    optional: bool = False


@dataclass
class Bound:
    """Validated, normalised operands ready for a formula."""

    values: dict[str, Decimal]
    result_scale: Scale = Scale.UNITS
    currency: str | None = None
    unit: Unit | None = None
    steps: list[CalcStep] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _finite(name: str, value: Decimal) -> None:
    if not value.is_finite():
        raise CalcError(f"input {name!r} is not a finite number", context={"input": name})
    if abs(value) >= PrecisionPolicy.MAX_ABS:
        raise CalcError(
            f"input {name!r} is implausibly large ({value}); check its scale",
            context={"input": name},
        )


def _normalise(name: str, item: CalcInput, kind: Kind, bound: Bound) -> Decimal:
    allowed = _KIND_UNITS[kind]
    if item.unit not in allowed:
        wanted = ", ".join(sorted(u.value for u in allowed))
        raise CalcError(
            f"input {name!r} has unit {item.unit.value!r} but this formula needs {wanted}",
            context={"input": name, "unit": item.unit.value},
        )
    _finite(name, item.value)
    value = item.value
    if item.unit is Unit.PERCENT and kind == "fraction":
        value = value / _HUNDRED
        bound.steps.append(
            CalcStep(
                description=f"{name}: percent converted to a fraction",
                expression=f"{fmt(item.value)} / 100",
                value=round_result(value),
            )
        )
    elif item.unit not in _UNSCALED and item.scale is not Scale.UNITS:
        value = value * SCALE_FACTOR[item.scale]
        bound.steps.append(
            CalcStep(
                description=f"{name}: {item.scale.value} normalised to units",
                expression=f"{fmt(item.value)} x {SCALE_FACTOR[item.scale]}",
                value=round_result(value),
            )
        )
    return value


def _check_match(groups: Sequence[Sequence[str]], inputs: Mapping[str, CalcInput]) -> None:
    for group in groups:
        present = [n for n in group if n in inputs]
        signatures = {(inputs[n].unit, inputs[n].currency) for n in present}
        if len(signatures) > 1:
            detail = ", ".join(
                f"{n}={inputs[n].unit.value}/{inputs[n].currency or '-'}" for n in present
            )
            raise CalcError(
                f"unit mismatch between {', '.join(present)}: {detail}; convert them to one unit "
                "and currency before calculating",
                context={"inputs": present},
            )


def _gap(a: Period, b: Period) -> tuple[int, int]:
    return abs((a.start - b.start).days), abs((a.end - b.end).days)


def _span(p: Period) -> str:
    return f"{p.start}..{p.end}"


def _length(p: Period) -> int:
    return (p.end - p.start).days + 1


def _check_alignment(
    mode: Alignment, inputs: Mapping[str, CalcInput], bound: Bound, tolerance_days: int = 7
) -> None:
    """Check that operands describe periods that can be compared; warn when they cannot be."""
    if mode == "none":
        return
    dated = {n: i.period for n, i in inputs.items() if i.period is not None}
    undated = sorted(set(inputs) - set(dated))
    if undated:
        bound.warnings.append(
            f"period not stated for {', '.join(undated)}; alignment with the other inputs was "
            "not checked"
        )
    if mode in {"yoy", "qoq"}:
        _check_pair(mode, dated)
    elif mode == "returns":
        _check_returns(dated, tolerance_days)
    else:
        _check_same(mode, dated, tolerance_days)


def _check_pair(mode: str, dated: Mapping[str, Period]) -> None:
    current, prior = dated.get("current"), dated.get("prior")
    if current is None or prior is None:
        return
    days = (current.end - prior.end).days
    low, high = (350, 380) if mode == "yoy" else (75, 107)
    if not low <= days <= high:
        raise CalcError(
            f"period mismatch: {mode.upper()} growth needs period ends {low}-{high} days apart; "
            f"current ends {current.end}, prior ends {prior.end} ({days} days)",
            context={"days_apart": days},
        )
    if abs(_length(current) - _length(prior)) > 20:
        raise CalcError(
            f"period mismatch: current covers {_length(current)} days and prior "
            f"{_length(prior)}; a quarter cannot be compared with a year",
            context={"current_days": _length(current), "prior_days": _length(prior)},
        )


def _check_same(mode: str, dated: Mapping[str, Period], tolerance_days: int) -> None:
    names = list(dated)
    for other in names[1:]:
        start_gap, end_gap = _gap(dated[names[0]], dated[other])
        too_far = end_gap > tolerance_days or (mode == "same_flow" and start_gap > tolerance_days)
        if too_far:
            raise CalcError(
                f"period mismatch between {names[0]} ({_span(dated[names[0]])}) and {other} "
                f"({_span(dated[other])}); both must describe the same period",
                context={"inputs": [names[0], other]},
            )


def _check_returns(dated: Mapping[str, Period], tolerance_days: int) -> None:
    """A flow over a period against balances at its end (and, for an average, its start)."""
    flows = [n for n in dated if not n.endswith(("_end", "_begin"))]
    if not flows:
        return
    flow = dated[flows[0]]
    for name, period in dated.items():
        if name.endswith("_end") and abs((period.end - flow.end).days) > tolerance_days:
            raise CalcError(
                f"period mismatch: {name} is at {period.end} but {flows[0]} ends {flow.end}",
                context={"input": name},
            )
        if name.endswith("_begin"):
            expected = flow.start - timedelta(days=1)
            if abs((period.end - expected).days) > tolerance_days:
                raise CalcError(
                    f"period mismatch: {name} is at {period.end} but the opening balance for "
                    f"{flows[0]} (starting {flow.start}) is at {expected}",
                    context={"input": name},
                )


def bind(
    specs: Sequence[InputSpec] | None,
    inputs: Mapping[str, CalcInput],
    *,
    match: Sequence[Sequence[str]] = (),
    alignment: Alignment = "none",
    min_dynamic: int = 1,
) -> Bound:
    """Validate ``inputs`` against a formula's declaration and normalise them.

    Args:
        specs: The formula's named operands, or ``None`` for a formula over labelled entries
            (statistics, ranking), where every input is a ``any``-kind operand and all must share
            one unit and currency.
        inputs: What the caller supplied.
        match: Groups of operand names that must share unit and currency.
        alignment: Period rule between the operands.
        min_dynamic: Minimum number of entries for a labelled-entries formula.

    Raises:
        CalcError: Unknown or missing input, wrong unit family, mismatched unit or currency,
            mismatched periods, non-finite or implausible value.
    """
    bound = Bound(values={})
    if specs is None:
        if len(inputs) < min_dynamic:
            raise CalcError(
                f"this calculation needs at least {min_dynamic} inputs; got {len(inputs)}",
                context={"count": len(inputs)},
            )
        kinds: dict[str, Kind] = dict.fromkeys(inputs, "any")
        groups: Sequence[Sequence[str]] = [list(inputs)]
    else:
        known = {s.name for s in specs}
        unknown = sorted(set(inputs) - known)
        if unknown:
            raise CalcError(
                f"unknown input(s) {', '.join(unknown)}; this formula takes "
                f"{', '.join(sorted(known))}",
                context={"unknown": unknown},
            )
        missing = [s.name for s in specs if not s.optional and s.name not in inputs]
        if missing:
            raise CalcError(
                f"missing required input(s): {', '.join(missing)}", context={"missing": missing}
            )
        kinds = {s.name: s.kind for s in specs}
        groups = match
    for name, item in inputs.items():
        bound.values[name] = _normalise(name, item, kinds[name], bound)
    _check_match(groups, inputs)
    money = [i for i in inputs.values() if i.unit is Unit.CURRENCY]
    bound.result_scale = (
        money[0].scale if money and len({i.scale for i in money}) == 1 else Scale.UNITS
    )
    first = money[0] if money else next(iter(inputs.values()))
    bound.currency = first.currency
    bound.unit = first.unit
    _check_alignment(alignment, inputs, bound)
    return bound
