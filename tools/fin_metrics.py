"""Canonical metric definitions and each provider's name for them (T04; PRD §36, SYN-006).

Four providers describe the same income statement in four vocabularies: FMP ``revenue``, SEC XBRL
``RevenueFromContractWithCustomerExcludingAssessedTax``, Yahoo ``annualTotalRevenue``, Alpha Vantage
``totalRevenue``. One table maps them all onto a canonical name, so adding a provider is adding a
column and adding a metric is adding a row — and so a reader can audit every mapping in one place.

Three rules are encoded here because each was found in a real payload, not assumed:

**Sign.** FMP and Yahoo report cash *outflows* as negative numbers (``capitalExpenditure:
-115948000000``); XBRL and Alpha Vantage report the same payment as positive. The canonical sign for
``CapitalExpenditure``, ``DividendsPaid`` and ``StockRepurchased`` is **positive = cash spent**, and
the per-provider ``sign`` factor converts. Without it a reconciliation reports a 200% discrepancy
for two sources that agree to the dollar.

**GAAP basis.** EBITDA and free cash flow are provider-defined, not GAAP line items; they are marked
``gaap=False`` so a comparison across providers is labelled a definition difference rather than a
disagreement (Blueprint §8).

**Derived ratios.** Margins and the current ratio are *computed* from two reported lines for every
provider that lacks them, and marked ``derived``; FMP's own are used as FMP reports them, so the two
can be reconciled against each other.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

from ara.models.enums import Unit
from tools.fin_models import ProviderName, StatementType

__all__ = [
    "DERIVED_RATIOS",
    "METRICS",
    "RATIO_METRICS",
    "MetricDef",
    "metrics_for",
]


@dataclass(frozen=True, slots=True)
class MetricDef:
    """One canonical metric and how each provider names it.

    Args:
        name: Canonical name, identical across providers and across statements.
        statement: Which statement it belongs to.
        unit: What it measures. ``CURRENCY`` figures carry the filer's reporting currency.
        gaap: True for a GAAP line item, False for a provider-defined figure, None when no basis
            applies (a share count).
        fmp: FMP's field name, or None when FMP has no such line.
        xbrl: us-gaap concepts in preference order; the first with data for a period is used.
        yahoo: Yahoo fundamentals type without its ``annual``/``quarterly`` prefix.
        alphavantage: Alpha Vantage field name.
        instant: True for balance-sheet items, which are dated points rather than periods.
        sign: Per-provider multiplier that converts the provider's sign convention to canonical.
    """

    name: str
    statement: StatementType
    unit: Unit
    gaap: bool | None
    fmp: str | None = None
    xbrl: tuple[str, ...] = ()
    yahoo: str | None = None
    alphavantage: str | None = None
    instant: bool = False
    sign: dict[ProviderName, int] = field(default_factory=dict)

    def sign_for(self, provider: ProviderName) -> int:
        """Return the factor (+1 or -1) that makes ``provider``'s value canonical."""
        return self.sign.get(provider, 1)


_OUTFLOW_NEGATIVE: Final[dict[ProviderName, int]] = {"fmp": -1, "yahoo": -1}
_C = Unit.CURRENCY

METRICS: Final[tuple[MetricDef, ...]] = (
    # ------------------------------------------------------------------ income statement
    MetricDef("Revenue", "income", _C, True, "revenue",
              ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
               "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"),
              "TotalRevenue", "totalRevenue"),
    MetricDef("CostOfRevenue", "income", _C, True, "costOfRevenue",
              ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"),
              "CostOfRevenue", "costOfRevenue"),
    MetricDef("GrossProfit", "income", _C, True, "grossProfit", ("GrossProfit",),
              "GrossProfit", "grossProfit"),
    MetricDef("ResearchAndDevelopment", "income", _C, True, "researchAndDevelopmentExpenses",
              ("ResearchAndDevelopmentExpense",
               "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"),
              "ResearchAndDevelopment", "researchAndDevelopment"),
    MetricDef("SellingGeneralAdministrative", "income", _C, True,
              "sellingGeneralAndAdministrativeExpenses",
              ("SellingGeneralAndAdministrativeExpense",),
              "SellingGeneralAndAdministration", "sellingGeneralAndAdministrative"),
    MetricDef("OperatingExpenses", "income", _C, True, "operatingExpenses",
              ("OperatingExpenses",), "OperatingExpense", "operatingExpenses"),
    MetricDef("OperatingIncome", "income", _C, True, "operatingIncome",
              ("OperatingIncomeLoss",), "OperatingIncome", "operatingIncome"),
    MetricDef("InterestExpense", "income", _C, True, "interestExpense",
              ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"),
              "InterestExpense", "interestExpense"),
    MetricDef("IncomeBeforeTax", "income", _C, True, "incomeBeforeTax",
              ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
              "PretaxIncome", "incomeBeforeTax"),
    MetricDef("IncomeTaxExpense", "income", _C, True, "incomeTaxExpense",
              ("IncomeTaxExpenseBenefit",), "TaxProvision", "incomeTaxExpense"),
    MetricDef("NetIncome", "income", _C, True, "netIncome", ("NetIncomeLoss", "ProfitLoss"),
              "NetIncome", "netIncome"),
    MetricDef("EPSBasic", "income", Unit.PER_SHARE, True, "eps", ("EarningsPerShareBasic",),
              "BasicEPS", None),
    MetricDef("EPSDiluted", "income", Unit.PER_SHARE, True, "epsDiluted",
              ("EarningsPerShareDiluted",), "DilutedEPS", None),
    MetricDef("SharesBasic", "income", Unit.SHARES, None, "weightedAverageShsOut",
              ("WeightedAverageNumberOfSharesOutstandingBasic",), "BasicAverageShares", None),
    MetricDef("SharesDiluted", "income", Unit.SHARES, None, "weightedAverageShsOutDil",
              ("WeightedAverageNumberOfDilutedSharesOutstanding",), "DilutedAverageShares", None),
    MetricDef("DepreciationAndAmortization", "income", _C, True, "depreciationAndAmortization",
              ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization"),
              "DepreciationAndAmortization", "depreciationAndAmortization"),
    MetricDef("EBITDA", "income", _C, False, "ebitda", (), "EBITDA", "ebitda"),
    # ------------------------------------------------------------------ balance sheet
    MetricDef("Cash", "balance", _C, True, "cashAndCashEquivalents",
              ("CashAndCashEquivalentsAtCarryingValue",), "CashAndCashEquivalents",
              "cashAndCashEquivalentsAtCarryingValue", instant=True),
    MetricDef("AccountsReceivable", "balance", _C, True, "netReceivables",
              ("AccountsReceivableNetCurrent",), "AccountsReceivable", "currentNetReceivables",
              instant=True),
    MetricDef("Inventory", "balance", _C, True, "inventory", ("InventoryNet",), "Inventory",
              "inventory", instant=True),
    MetricDef("TotalCurrentAssets", "balance", _C, True, "totalCurrentAssets", ("AssetsCurrent",),
              "CurrentAssets", "totalCurrentAssets", instant=True),
    MetricDef("TotalAssets", "balance", _C, True, "totalAssets", ("Assets",), "TotalAssets",
              "totalAssets", instant=True),
    MetricDef("TotalCurrentLiabilities", "balance", _C, True, "totalCurrentLiabilities",
              ("LiabilitiesCurrent",), "CurrentLiabilities", "totalCurrentLiabilities",
              instant=True),
    MetricDef("TotalLiabilities", "balance", _C, True, "totalLiabilities", ("Liabilities",),
              "TotalLiabilitiesNetMinorityInterest", "totalLiabilities", instant=True),
    MetricDef("ShareholdersEquity", "balance", _C, True, "totalStockholdersEquity",
              ("StockholdersEquity",), "StockholdersEquity", "totalShareholderEquity",
              instant=True),
    MetricDef("LongTermDebt", "balance", _C, True, "longTermDebt", ("LongTermDebtNoncurrent",),
              "LongTermDebt", "longTermDebtNoncurrent", instant=True),
    MetricDef("TotalDebt", "balance", _C, False, "totalDebt", (), "TotalDebt",
              "shortLongTermDebtTotal", instant=True),
    MetricDef("Goodwill", "balance", _C, True, "goodwill", ("Goodwill",), "Goodwill", "goodwill",
              instant=True),
    MetricDef("RetainedEarnings", "balance", _C, True, "retainedEarnings",
              ("RetainedEarningsAccumulatedDeficit",), "RetainedEarnings", "retainedEarnings",
              instant=True),
    # ------------------------------------------------------------------ cash-flow statement
    MetricDef("OperatingCashFlow", "cashflow", _C, True, "netCashProvidedByOperatingActivities",
              ("NetCashProvidedByUsedInOperatingActivities",), "OperatingCashFlow",
              "operatingCashflow"),
    MetricDef("InvestingCashFlow", "cashflow", _C, True, "netCashProvidedByInvestingActivities",
              ("NetCashProvidedByUsedInInvestingActivities",), "InvestingCashFlow",
              "cashflowFromInvestment"),
    MetricDef("FinancingCashFlow", "cashflow", _C, True, "netCashProvidedByFinancingActivities",
              ("NetCashProvidedByUsedInFinancingActivities",), "FinancingCashFlow",
              "cashflowFromFinancing"),
    MetricDef("CapitalExpenditure", "cashflow", _C, True, "capitalExpenditure",
              ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
              "CapitalExpenditure", "capitalExpenditures", sign=_OUTFLOW_NEGATIVE),
    MetricDef("DividendsPaid", "cashflow", _C, True, "netDividendsPaid",
              ("PaymentsOfDividends", "PaymentsOfDividendsCommonStock"), "CashDividendsPaid",
              "dividendPayout", sign=_OUTFLOW_NEGATIVE),
    MetricDef("StockRepurchased", "cashflow", _C, True, "commonStockRepurchased",
              ("PaymentsForRepurchaseOfCommonStock",), "RepurchaseOfCapitalStock",
              "paymentsForRepurchaseOfCommonStock", sign=_OUTFLOW_NEGATIVE),
    MetricDef("StockBasedCompensation", "cashflow", _C, True, "stockBasedCompensation",
              ("ShareBasedCompensation",), "StockBasedCompensation", "stockBasedCompensation"),
    MetricDef("FreeCashFlow", "cashflow", _C, False, "freeCashFlow", (), "FreeCashFlow", None),
)  # fmt: skip

#: FMP's ``/ratios`` field for each canonical ratio. Every one is a *fraction* (a 0.69 gross
#: margin, not 69): the canonical unit is ``Unit.RATIO`` throughout, never a mix of percent and
#: ratio, which is the unit confusion source A4.2 warns about.
RATIO_METRICS: Final[dict[str, str]] = {
    "GrossMargin": "grossProfitMargin",
    "OperatingMargin": "operatingProfitMargin",
    "NetMargin": "netProfitMargin",
    "CurrentRatio": "currentRatio",
    "QuickRatio": "quickRatio",
    "DebtToEquity": "debtToEquityRatio",
    "InterestCoverage": "interestCoverageRatio",
    "PriceToEarnings": "priceToEarningsRatio",
    "PriceToBook": "priceToBookRatio",
    "DividendYield": "dividendYield",
}

#: Ratios ARA-1 computes itself for providers that do not publish them: (numerator, denominator).
#: Only definitions that are unambiguous across providers; the others (debt-to-equity, coverage)
#: differ in what counts as debt or earnings, so they stay FMP-only rather than invite a false
#: discrepancy.
DERIVED_RATIOS: Final[dict[str, tuple[str, str]]] = {
    "GrossMargin": ("GrossProfit", "Revenue"),
    "OperatingMargin": ("OperatingIncome", "Revenue"),
    "NetMargin": ("NetIncome", "Revenue"),
    "CurrentRatio": ("TotalCurrentAssets", "TotalCurrentLiabilities"),
}

#: Ratios whose FMP value is a definition the others do not share.
NON_GAAP_RATIOS: Final[frozenset[str]] = frozenset(
    {"QuickRatio", "DebtToEquity", "InterestCoverage", "PriceToEarnings", "PriceToBook",
     "DividendYield"}
)  # fmt: skip

_ZERO: Final[Decimal] = Decimal(0)


def metrics_for(statement: StatementType) -> tuple[MetricDef, ...]:
    """Return the canonical metrics of ``statement`` (empty for ``ratios``, which is special)."""
    return tuple(metric for metric in METRICS if metric.statement == statement)
