"""The formula registry: which formulas exist, what they take, and where they are documented.

A formula is registered once, here, with its operands, unit-matching groups and period rule. Its
*documentation* - definition text, standard references and the verification record - lives in
``tools/formulas.yaml`` and is loaded and cross-checked against this table: a formula with no
documentation, or documentation for no formula, fails :func:`load_formula_docs`. That is what
makes "every formula documented" an invariant rather than a promise.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ara.errors import CalcError, ConfigError
from ara.models.enums import CalcType
from tools import calc_dcf, calc_formulas, calc_stats
from tools.calc_models import CalcParams
from tools.calc_support import Alignment, Calc, InputSpec, Outcome

__all__ = [
    "ENGINE_VERSION",
    "FORMULAS",
    "FormulaDoc",
    "FormulaSpec",
    "load_formula_docs",
    "resolve_formula",
]

#: Bumped whenever a formula's behaviour changes; stamped on every CalcRecord.
ENGINE_VERSION = "1.0.0"

FORMULAS_YAML = Path(__file__).with_name("formulas.yaml")

FormulaFn = Callable[[Calc, str], Outcome]


@dataclass(frozen=True)
class FormulaSpec:
    """How to bind and run one formula.

    Args:
        formula_id: Key into ``formulas.yaml``.
        calc_type: The :class:`~ara.models.enums.CalcType` it implements.
        fn: The arithmetic.
        inputs: Named operands, or ``None`` for labelled entries (statistics, ranking).
        match: Groups of operands that must share unit and currency.
        alignment: Period rule between operands.
        min_entries: Minimum entries for a labelled-entries formula.
    """

    formula_id: str
    calc_type: CalcType
    fn: FormulaFn
    inputs: tuple[InputSpec, ...] | None
    match: tuple[tuple[str, ...], ...] = ()
    alignment: Alignment = "none"
    min_entries: int = 1


def _m(*names: str, optional: tuple[str, ...] = ()) -> tuple[InputSpec, ...]:
    return (
        *(InputSpec(n, "money") for n in names),
        *(InputSpec(n, "money", optional=True) for n in optional),
    )


def _f(*names: str) -> tuple[InputSpec, ...]:
    return tuple(InputSpec(n, "fraction") for n in names)


_GROWTH_INPUTS = (InputSpec("current", "any"), InputSpec("prior", "any"))
_MARGIN_NUMERATORS = {"gross": "gross_profit", "operating": "operating_income", "net": "net_income"}


def _specs() -> list[FormulaSpec]:
    t = CalcType
    f = calc_formulas
    out = [
        FormulaSpec(
            "growth_yoy", t.GROWTH_YOY, f.growth, _GROWTH_INPUTS, (("current", "prior"),), "yoy"
        ),
        FormulaSpec(
            "growth_qoq", t.GROWTH_QOQ, f.growth, _GROWTH_INPUTS, (("current", "prior"),), "qoq"
        ),
        FormulaSpec(
            "cagr",
            t.CAGR,
            f.cagr,
            (InputSpec("begin", "any"), InputSpec("end", "any")),
            (("begin", "end"),),
        ),
        FormulaSpec(
            "ebitda",
            t.EBITDA,
            f.ebitda,
            _m("operating_income", "depreciation_amortization"),
            (("operating_income", "depreciation_amortization"),),
            "same_flow",
        ),
        FormulaSpec(
            "ebitda_margin",
            t.EBITDA_MARGIN,
            f.ebitda_margin,
            _m("ebitda", "revenue"),
            (("ebitda", "revenue"),),
            "same_flow",
        ),
        FormulaSpec(
            "roe",
            t.ROE,
            f.roe,
            _m("net_income", "equity_end", optional=("equity_begin",)),
            (("net_income", "equity_end", "equity_begin"),),
            "returns",
        ),
        FormulaSpec(
            "roa",
            t.ROA,
            f.roa,
            _m("net_income", "assets_end", optional=("assets_begin",)),
            (("net_income", "assets_end", "assets_begin"),),
            "returns",
        ),
        FormulaSpec(
            "roic",
            t.ROIC,
            f.roic,
            (
                *_m(
                    "invested_capital_end",
                    optional=("nopat", "operating_income", "invested_capital_begin"),
                ),
                InputSpec("tax_rate", "fraction", optional=True),
            ),
            (("nopat", "operating_income", "invested_capital_end", "invested_capital_begin"),),
            "returns",
        ),
        FormulaSpec(
            "free_cash_flow",
            t.FREE_CASH_FLOW,
            f.free_cash_flow,
            _m("operating_cash_flow", "capital_expenditures"),
            (("operating_cash_flow", "capital_expenditures"),),
            "same_flow",
        ),
        FormulaSpec(
            "debt_to_equity",
            t.LEVERAGE,
            f.debt_to_equity,
            _m("total_debt", "total_equity"),
            (("total_debt", "total_equity"),),
            "same_end",
        ),
        FormulaSpec(
            "net_debt_to_ebitda",
            t.LEVERAGE,
            f.net_debt_to_ebitda,
            _m("total_debt", "cash", "ebitda"),
            (("total_debt", "cash", "ebitda"),),
            "same_end",
        ),
        FormulaSpec(
            "interest_coverage",
            t.COVERAGE,
            f.coverage,
            _m("ebit", "interest_expense"),
            (("ebit", "interest_expense"),),
            "same_flow",
        ),
        FormulaSpec(
            "ev_ebitda",
            t.EV_EBITDA,
            f.ev_ebitda,
            _m(
                "market_cap",
                "total_debt",
                "cash",
                "ebitda",
                optional=("preferred_equity", "noncontrolling_interest"),
            ),
            (
                (
                    "market_cap",
                    "total_debt",
                    "cash",
                    "ebitda",
                    "preferred_equity",
                    "noncontrolling_interest",
                ),
            ),
        ),
        FormulaSpec(
            "efficiency_ratio",
            t.EFFICIENCY_RATIO,
            f.efficiency_ratio,
            _m("noninterest_expense", "net_interest_income", "noninterest_income"),
            (("noninterest_expense", "net_interest_income", "noninterest_income"),),
            "same_flow",
        ),
        FormulaSpec(
            "basis_point_delta",
            t.BASIS_POINT_DELTA,
            f.basis_point_delta,
            _f("from_value", "to_value"),
            (("from_value", "to_value"),),
        ),
        FormulaSpec(
            "dcf",
            t.DCF,
            calc_dcf.dcf,
            (
                *_m("base_fcf", optional=("net_debt",)),
                InputSpec("shares", "shares", optional=True),
            ),
            (("base_fcf", "net_debt"),),
        ),
        FormulaSpec(
            "ratio",
            t.RATIO,
            f.ratio,
            (InputSpec("numerator", "any"), InputSpec("denominator", "any")),
            (("numerator", "denominator"),),
            "same_flow",
        ),
        FormulaSpec("peer_rank", t.PEER_RANKING, calc_stats.peer_rank, None, min_entries=2),
    ]
    out += [
        FormulaSpec(
            f"margin_{kind}",
            t.MARGIN,
            f.margin,
            _m(numerator, "revenue"),
            ((numerator, "revenue"),),
            "same_flow",
        )
        for kind, numerator in _MARGIN_NUMERATORS.items()
    ]
    out += [
        FormulaSpec(
            f"pe_{basis}",
            t.PE_RATIO,
            f.pe_ratio,
            (InputSpec("price", "per_share"), InputSpec("eps", "per_share")),
            (("price", "eps"),),
        )
        for basis in ("ttm", "forward")
    ]
    stats = {
        "mean": calc_stats.stat_mean,
        "median": calc_stats.stat_median,
        "stdev": calc_stats.stat_stdev,
        "percentile": calc_stats.stat_percentile,
        "min": calc_stats.stat_min,
        "max": calc_stats.stat_max,
    }
    out += [
        FormulaSpec(f"stat_{name}", t.SUMMARY_STATISTICS, fn, None) for name, fn in stats.items()
    ]
    return out


FORMULAS: dict[str, FormulaSpec] = {spec.formula_id: spec for spec in _specs()}

_VARIANT_PARAM: dict[CalcType, tuple[str, str]] = {
    CalcType.MARGIN: ("kind", "margin_{}"),
    CalcType.LEVERAGE: ("kind", "{}"),
    CalcType.SUMMARY_STATISTICS: ("statistic", "stat_{}"),
}
_FIXED: dict[CalcType, str] = {
    CalcType.GROWTH_YOY: "growth_yoy",
    CalcType.GROWTH_QOQ: "growth_qoq",
    CalcType.CAGR: "cagr",
    CalcType.EBITDA: "ebitda",
    CalcType.EBITDA_MARGIN: "ebitda_margin",
    CalcType.ROE: "roe",
    CalcType.ROA: "roa",
    CalcType.ROIC: "roic",
    CalcType.FREE_CASH_FLOW: "free_cash_flow",
    CalcType.COVERAGE: "interest_coverage",
    CalcType.EV_EBITDA: "ev_ebitda",
    CalcType.DCF: "dcf",
    CalcType.EFFICIENCY_RATIO: "efficiency_ratio",
    CalcType.BASIS_POINT_DELTA: "basis_point_delta",
    CalcType.PEER_RANKING: "peer_rank",
    CalcType.RATIO: "ratio",
}


def resolve_formula(calc_type: CalcType, params: CalcParams) -> FormulaSpec:
    """Return the formula for ``calc_type`` and its variant parameter.

    Raises:
        CalcError: If a variant is required and missing or unknown.
    """
    if calc_type is CalcType.PE_RATIO:
        return FORMULAS[f"pe_{params.basis or 'ttm'}"]
    if calc_type in _VARIANT_PARAM:
        param, pattern = _VARIANT_PARAM[calc_type]
        value = getattr(params, param)
        formula_id = pattern.format(value) if value else ""
        if formula_id not in FORMULAS or FORMULAS[formula_id].calc_type is not calc_type:
            options = sorted(k for k, s in FORMULAS.items() if s.calc_type is calc_type)
            raise CalcError(
                f"{calc_type.value} needs params.{param} to be one of "
                f"{[o.removeprefix(pattern.split('{')[0]) for o in options]}; got {value!r}"
            )
        return FORMULAS[formula_id]
    return FORMULAS[_FIXED[calc_type]]


class Reference(BaseModel):
    """A standard reference for a formula."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3)
    url: str | None = None
    note: str | None = None


class Verification(BaseModel):
    """How the definition was checked (CLAUDE.md section 0.4)."""

    model_config = ConfigDict(extra="forbid")

    method: str = Field(min_length=10)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_text_claim: str | None = None


class FormulaDoc(BaseModel):
    """The documentation of one formula."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str = Field(min_length=3)
    calc_type: CalcType
    formula: str = Field(min_length=3, max_length=500)
    definition: str = Field(min_length=20)
    inputs: dict[str, str]
    result_unit: str
    guards: list[str] = Field(min_length=1)
    references: list[Reference] = Field(min_length=1)
    verification: Verification


@cache
def load_formula_docs(path: Path = FORMULAS_YAML) -> dict[str, FormulaDoc]:
    """Load ``formulas.yaml`` and check it covers exactly the registered formulas.

    Raises:
        ConfigError: If the file is unreadable or malformed, a formula has no documentation,
            documentation names no formula, or an entry's calculation type disagrees.
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        docs = {d["id"]: FormulaDoc.model_validate(d) for d in raw["formulas"]}
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValidationError) as exc:
        raise ConfigError(f"cannot load formula documentation {path}: {exc}") from exc
    missing, extra = sorted(set(FORMULAS) - set(docs)), sorted(set(docs) - set(FORMULAS))
    if missing or extra:
        raise ConfigError(
            f"formulas.yaml and the registry disagree: undocumented={missing}, unregistered={extra}"
        )
    for formula_id, doc in docs.items():
        if doc.calc_type is not FORMULAS[formula_id].calc_type:
            raise ConfigError(
                f"formula {formula_id!r} is documented under the wrong calculation type"
            )
        declared = (
            None
            if FORMULAS[formula_id].inputs is None
            else {s.name for s in FORMULAS[formula_id].inputs or ()}
        )
        if declared is not None and set(doc.inputs) != declared:
            raise ConfigError(
                f"formula {formula_id!r} documents inputs {sorted(doc.inputs)} but takes "
                f"{sorted(declared)}"
            )
    return docs
