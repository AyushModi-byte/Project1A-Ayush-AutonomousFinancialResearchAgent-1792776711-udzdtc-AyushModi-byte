"""Claim validation and the independence configuration for ``fact_checker`` (P16)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import ConfigError
from ara.models.enums import Scale
from tests.unit.fc_support import wire
from tools.fc_config import (
    load_fact_check_config,
    load_origin_map,
)
from tools.fc_parse import (
    METRIC_CATALOG,
    ClaimRejectedError,
    NumericClaim,
    QualitativeClaim,
    extract_numbers,
    validate_claim,
)

D = Decimal
TODAY = date(2026, 10, 7)
CLAIM = "Microsoft's FY2025 revenue was $281.7 billion."


def check(text: str = CLAIM, hint: str | None = None, **over: Any) -> NumericClaim:
    out = validate_claim(text, wire(**over), today=TODAY, ticker_hint=hint)
    assert isinstance(out, NumericClaim)
    return out


# --------------------------------------------------------------------------- number extraction
@pytest.mark.parametrize(
    ("text", "base", "half", "percent"),
    [
        ("$281.7 billion", D(281_700_000_000), D(50_000_000), False),
        ("$1,234 million", D(1_234_000_000), D(500_000), False),
        ("revenue of 245 bn", D(245_000_000_000), D(500_000_000), False),
        ("margin was 69.4%", D("69.4"), D("0.05"), True),
        ("grew 12 percent", D(12), D("0.5"), True),
        ("EPS of $11.80", D("11.80"), D("0.005"), False),
        ("1.2 trillion", D(1_200_000_000_000), D(50_000_000_000), False),
    ],
)
def test_numbers_carry_the_precision_they_were_written_to(
    text: str, base: Decimal, half: Decimal, percent: bool
) -> None:
    token = extract_numbers(text)[0]
    assert (token.base_value, token.halfwidth, token.is_percent) == (base, half, percent)


def test_a_bare_month_count_is_not_read_as_millions() -> None:
    assert extract_numbers("over 5 months")[0].base_value == D(5)


# --------------------------------------------------------------------------- validation: accepted
def test_a_well_formed_claim_is_accepted_with_its_period_and_precision() -> None:
    claim = check()
    assert (claim.ticker, claim.metric.name, claim.period_label) == ("MSFT", "Revenue", "FY2025")
    assert claim.value == D(281_700_000_000)
    assert claim.halfwidth == D(50_000_000)
    assert claim.currency == "USD"
    assert claim.assertion().rounding_halfwidth_pct is not None


def test_a_quarter_makes_a_quarterly_label() -> None:
    assert check(quarter=3).period_label == "FY2025Q3"


def test_a_percentage_is_stored_as_a_ratio() -> None:
    claim = check(
        "Gross margin was 69.4% in FY2025.",
        metric="Gross margin",
        value=D("69.4"),
        scale=Scale.UNITS,
        unit="percent",
        currency=None,
    )
    assert claim.metric.name == "GrossMargin"
    assert claim.value == D("0.694")
    assert claim.currency is None


def test_a_loss_is_signed_negative() -> None:
    claim = check(
        "The company posted a net loss of $5 billion in FY2025.",
        metric="NetIncome",
        value=D(5),
        is_negative=True,
    )
    assert claim.value == D(-5_000_000_000)


def test_the_callers_ticker_overrides_the_models() -> None:
    assert check(hint="aapl").ticker == "AAPL"


def test_a_dollar_sign_supplies_the_currency_the_model_left_out() -> None:
    assert check(currency=None).currency == "USD"


def test_a_qualitative_claim_needs_only_a_company() -> None:
    out = validate_claim(
        "Microsoft expanded its AI capacity.",
        wire(kind="qualitative", metric=None, value=None, unit=None),
        today=TODAY,
    )
    assert isinstance(out, QualitativeClaim)
    assert out.assertion().kind == "qualitative"


# --------------------------------------------------------------------------- validation: rejected
@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"value": D("281.8")}, "does not appear"),  # the model changed the digits
        ({"scale": Scale.MILLIONS}, "does not appear"),  # ... or the scale
        ({"fiscal_year": None}, "no fiscal period"),
        ({"fiscal_year": 1899}, "outside"),
        ({"fiscal_year": 2031}, "outside"),
        ({"metric": "Moonshots"}, "not a metric"),
        ({"metric": None}, "no financial metric"),
        ({"unit": "percent"}, "does not appear"),  # a dollar figure labelled a percentage
        ({"ticker": "not a ticker!"}, "not a valid ticker"),
        ({"ticker": None, "company": None}, "name the company"),
        ({"value": None}, "figure and its unit"),
        ({"currency": "dollars"}, "ISO 4217"),
        ({"is_negative": True}, "never says loss"),
    ],
)
def test_a_reading_the_sentence_does_not_support_is_rejected(
    over: dict[str, Any], reason: str
) -> None:
    with pytest.raises(ClaimRejectedError, match=reason):
        check(**over)


def test_a_metric_of_the_wrong_kind_for_the_figure_is_rejected() -> None:
    with pytest.raises(ClaimRejectedError, match="currency metric"):
        check("Revenue was 12%.", value=D(12), scale=Scale.UNITS, unit="percent")


def test_money_with_no_dollar_sign_and_no_currency_is_rejected() -> None:
    with pytest.raises(ClaimRejectedError, match="no currency"):
        check("Revenue was 281.7 billion in FY2025.", currency=None)


def test_a_qualitative_claim_about_nobody_is_rejected() -> None:
    with pytest.raises(ClaimRejectedError, match="company"):
        validate_claim(
            "Growth was strong.", wire(kind="qualitative", ticker=None, company=None), today=TODAY
        )


def test_every_catalogued_metric_has_a_statement_and_unit() -> None:
    assert {"Revenue", "NetIncome", "EPSDiluted", "GrossMargin"} <= set(METRIC_CATALOG)
    assert METRIC_CATALOG["GrossMargin"].statement == "ratios"


# --------------------------------------------------------------------------- configuration
def test_the_shipped_thresholds_match_the_prd() -> None:
    cfg = load_fact_check_config()
    assert (cfg.tolerance_pct, cfg.flag_pct, cfg.min_independent_origins) == (D(1), D(5), 2)
    assert cfg.confidence.single_other_cap <= cfg.confidence.single_primary_cap < 1
    assert cfg.tier_weight(1) > cfg.tier_weight(4)  # news outranks nothing above filings (E2)


def test_aggregator_mirrors_are_one_origin() -> None:
    origins = load_origin_map()
    yahoo_api = origins.for_provider("yahoo")
    yahoo_site = origins.for_url("https://finance.yahoo.com/quote/MSFT")
    assert yahoo_api is not None
    assert yahoo_site is not None
    assert yahoo_api.id == yahoo_site.id == "yahoo_finance"
    sec_provider, sec_site = (
        origins.for_provider("sec_xbrl"),
        origins.for_url("https://data.sec.gov/x"),
    )
    assert sec_provider is not None
    assert sec_site is not None
    assert sec_provider.id == sec_site.id == "sec_edgar"


def test_fmp_and_sec_are_different_origins() -> None:
    origins = load_origin_map()
    fmp, sec = origins.for_provider("fmp"), origins.for_provider("sec_xbrl")
    assert fmp is not None
    assert sec is not None
    assert fmp.id != sec.id
    assert sec.is_primary
    assert not fmp.is_primary


def test_an_unlisted_host_stands_alone_at_the_tier_it_was_given() -> None:
    origins = load_origin_map()
    one = origins.for_url("https://www.smallblog.example/post", tier=4)
    two = origins.for_url("https://other.example/post", tier=4)
    assert one is not None
    assert two is not None
    assert (one.id, one.listed, one.tier) == ("domain:smallblog.example", False, 4)
    assert one.id != two.id


def test_a_subdomain_of_a_listed_host_belongs_to_its_origin() -> None:
    reuters = load_origin_map().for_url("https://www.reuters.com/markets/x")
    assert reuters is not None
    assert reuters.id == "reuters"
    assert reuters.listed


@pytest.mark.parametrize(
    ("name", "origin"),
    [("sec_edgar", "sec_edgar"), ("fmp", "fmp"), ("yahoo", "yahoo_finance"), ("WSJ.com", "wsj")],
)
def test_caller_source_names_resolve_by_id_provider_or_host(name: str, origin: str) -> None:
    resolved = load_origin_map().by_name(name)
    assert resolved is not None
    assert resolved.id == origin


def test_a_nonsense_source_name_does_not_resolve() -> None:
    assert load_origin_map().by_name("trust me") is None


def test_the_origin_providers_include_every_t04_provider() -> None:
    origins = load_origin_map()
    assert {
        p
        for o in ("sec_edgar", "fmp", "yahoo_finance", "alpha_vantage")
        for p in origins.providers_of(o)
    } == {
        "sec_xbrl",
        "fmp",
        "yahoo",
        "alphavantage",
    }


def _write(tmp_path: Path, name: str, body: object) -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(body), encoding="utf-8")
    return path


def test_a_channel_in_two_origins_is_a_config_error(tmp_path: Path) -> None:
    origin = {"label": "x", "kind": "publisher", "tier": 4, "domains": ["same.com"]}
    path = _write(
        tmp_path,
        "o.yaml",
        {"version": 1, "origins": [{"id": "aa", **origin}, {"id": "bb", **origin}]},
    )
    with pytest.raises(ConfigError, match="exactly one origin"):
        load_origin_map(path)


def test_thresholds_out_of_order_are_a_config_error(tmp_path: Path) -> None:
    good = yaml.safe_load(Path("config/fact_check.yaml").read_text(encoding="utf-8"))
    path = _write(tmp_path, "c.yaml", {**good, "tolerance_pct": 9})
    with pytest.raises(ConfigError, match="below flag_pct"):
        load_fact_check_config(path)


def test_a_missing_config_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_origin_map(tmp_path / "nope.yaml")


def test_a_percentage_in_the_text_is_not_a_dollar_figure() -> None:
    with pytest.raises(ClaimRejectedError, match="does not appear"):
        check("Revenue was 281.7%.", value=D("281.7"), scale=Scale.UNITS, unit="currency")


def test_a_news_syndication_host_is_not_yahoo_finance() -> None:
    news = load_origin_map().for_url("https://news.yahoo.com/story")
    assert news is not None
    assert not news.listed
