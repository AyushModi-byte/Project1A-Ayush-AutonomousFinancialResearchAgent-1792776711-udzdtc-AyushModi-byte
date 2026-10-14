"""The metric registry, the entity directory and the tier table (P27).

Three hand-edited configuration files decide what the agent believes about names, companies and
sources, so each is tested against hostile input as well as the shipped file.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import ConfigError
from ara.models.enums import DocType, Unit
from synthesis.normalize.config import load_normalization_config
from synthesis.normalize.entity import EntityDirectory, Registrant, load_entity_dictionary
from synthesis.normalize.metric import alias_key, load_metric_registry
from synthesis.normalize.tiers import load_tier_table
from tests.unit.norm_support import SMALL_TABLE, real_registrants

CONFIG = Path(__file__).resolve().parents[2] / "config"


def _copy_config(tmp_path: Path, name: str) -> Path:
    """Copy a shipped file into ``tmp_path`` so a test can corrupt it."""
    shutil.copy(CONFIG / name, tmp_path / name)
    return tmp_path


def _edit(tmp_path: Path, name: str, edit: Callable[[dict[str, Any]], None]) -> Path:
    directory = _copy_config(tmp_path, name)
    document = yaml.safe_load((directory / name).read_text(encoding="utf-8"))
    edit(document)
    (directory / name).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return directory


# ================================================================================ metric registry
def test_the_shipped_registry_loads_and_lists_the_canonical_metrics() -> None:
    registry = load_metric_registry()
    assert {"Revenue", "NetIncome", "EPSDiluted", "FreeCashFlow", "GrossMargin"} <= set(
        registry.names
    )
    assert len(registry.names) == len(set(registry.names))


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("Revenues", "Revenue"),
        ("Total net sales", "Revenue"),
        ("TOTAL-NET-SALES", "Revenue"),
        ("net_sales", "Revenue"),
        ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenue"),
        ("income from operations", "OperatingIncome"),
        ("Cash flow from operations", "OperatingCashFlow"),
        ("capex", "CapitalExpenditure"),
        ("R&D", "ResearchAndDevelopment"),
        ("SG&A", "SellingGeneralAdministrative"),
        ("diluted EPS", "EPSDiluted"),
        ("Operating margin", "OperatingMargin"),
        ("number of employees", "Employees"),
    ],
)
def test_names_resolve_to_one_canonical_metric(raw: str, canonical: str) -> None:
    found = load_metric_registry().resolve(raw)
    assert found.status == "matched"
    assert found.metric is not None
    assert found.metric.name == canonical


def test_a_metrics_own_canonical_name_always_resolves_to_it() -> None:
    registry = load_metric_registry()
    for name in registry.names:
        found = registry.resolve(name)
        assert found.metric is not None
        assert found.metric.name == name


def test_every_t04_provider_field_resolves_to_the_canonical_name_t04_gave_it() -> None:
    """The registry and ``tools/fin_metrics.py`` are two tables of the same mapping; this is the
    test that keeps them one. Every FMP / XBRL / Yahoo / Alpha Vantage field name T04 maps must
    resolve here to the same canonical metric."""
    from tools.fin_metrics import METRICS, RATIO_METRICS

    registry = load_metric_registry()
    checked = 0
    for definition in METRICS:
        names = [definition.fmp, definition.yahoo, definition.alphavantage, *definition.xbrl]
        for field in (n for n in names if n):
            found = registry.resolve_field(field)
            assert found.metric is not None, f"{definition.name}: {field} is unregistered"
            assert found.metric.name == definition.name, f"{field} -> {found.metric.name}"
            checked += 1
        assert registry.get(definition.name) is not None
        assert registry.get(definition.name).gaap == definition.gaap or definition.gaap is None  # type: ignore[union-attr]
    for canonical, field in RATIO_METRICS.items():
        found = registry.resolve_field(field)
        assert found.metric is not None
        assert found.metric.name == canonical
        checked += 1
    assert checked > 100


def test_the_registry_units_agree_with_t04s() -> None:
    from tools.fin_metrics import METRICS

    registry = load_metric_registry()
    for definition in METRICS:
        mine = registry.get(definition.name)
        assert mine is not None
        assert mine.unit_kind is definition.unit, definition.name


def test_a_name_that_could_mean_two_metrics_is_ambiguous_not_guessed() -> None:
    registry = load_metric_registry()
    eps = registry.resolve("EPS")
    assert eps.status == "ambiguous"
    assert eps.metric is None
    assert eps.candidates == ("EPSBasic", "EPSDiluted")
    assert registry.resolve("margin").status == "ambiguous"


def test_an_unknown_name_is_unknown() -> None:
    found = load_metric_registry().resolve("customer happiness index")
    assert found.status == "unknown"
    assert found.metric is None


def test_a_qualifier_changes_the_basis_not_the_metric() -> None:
    registry = load_metric_registry()
    adjusted = registry.resolve("adjusted operating income")
    assert adjusted.metric is not None
    assert adjusted.metric.name == "OperatingIncome"
    assert adjusted.gaap_basis is False
    assert adjusted.qualified
    non_gaap = registry.resolve("non-GAAP net income")
    assert non_gaap.metric is not None
    assert non_gaap.metric.name == "NetIncome"
    assert non_gaap.gaap_basis is False
    gaap = registry.resolve("GAAP net income")
    assert gaap.gaap_basis is True
    plain = registry.resolve("net income")
    assert plain.gaap_basis is True
    assert not plain.qualified


def test_a_metric_that_is_never_gaap_stays_non_gaap() -> None:
    ebitda = load_metric_registry().resolve("EBITDA")
    assert ebitda.gaap_basis is False
    assert not ebitda.qualified


def test_prose_search_finds_phrases_acronyms_and_allowed_words_only() -> None:
    registry = load_metric_registry()
    text = (
        "Total net sales rose; net cash provided by operating activities was strong. "
        "Revenue grew. Cash was low and assets are mixed. EPS were up, and diluted EPS too."
    )
    hits = [
        (h.text, h.lookup.metric.name if h.lookup.metric else h.lookup.status)
        for h in registry.find_in_text(text)
    ]
    assert hits == [
        ("Total net sales", "Revenue"),
        ("net cash provided by operating activities", "OperatingCashFlow"),
        ("Revenue grew", "RevenueGrowth"),
        ("EPS", "ambiguous"),
        ("diluted EPS", "EPSDiluted"),
    ]


def test_prose_search_ignores_provider_field_names_and_lone_generic_words() -> None:
    registry = load_metric_registry()
    assert registry.find_in_text("the netIncome field and the Assets tag and cash") == []


def test_a_qualifier_just_before_a_prose_mention_sets_its_basis() -> None:
    hits = load_metric_registry().find_in_text("non-GAAP operating income was $5 billion")
    assert len(hits) == 1
    assert hits[0].lookup.gaap_basis is False


def test_prose_hits_do_not_overlap() -> None:
    hits = load_metric_registry().find_in_text("net cash provided by operating activities")
    assert len(hits) == 1


def test_alias_key_ignores_case_and_punctuation() -> None:
    assert alias_key("Net-Sales") == alias_key("net sales") == alias_key("NET_SALES") == "netsales"


def test_two_metrics_sharing_an_alias_are_refused_at_load(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["metrics"][1]["aliases"].append("total revenue")  # already Revenue's

    with pytest.raises(ConfigError, match="belongs to both"):
        load_metric_registry(_edit(tmp_path, "metrics_registry.yaml", edit))


def test_a_listed_ambiguous_name_that_is_also_an_alias_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["ambiguous"]["revenue"] = ["Revenue", "GrossProfit"]

    with pytest.raises(ConfigError, match="both an alias and listed as ambiguous"):
        load_metric_registry(_edit(tmp_path, "metrics_registry.yaml", edit))


def test_an_ambiguous_entry_naming_an_unknown_metric_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["ambiguous"]["profit"] = ["NetIncome", "Nonexistent"]

    with pytest.raises(ConfigError, match="two known metrics"):
        load_metric_registry(_edit(tmp_path, "metrics_registry.yaml", edit))


def test_a_duplicated_metric_name_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["metrics"].append(dict(doc["metrics"][0]))

    with pytest.raises(ConfigError):
        load_metric_registry(_edit(tmp_path, "metrics_registry.yaml", edit))


def test_an_unknown_key_in_the_registry_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["metrics"][0]["colour"] = "red"

    with pytest.raises(ConfigError):
        load_metric_registry(_edit(tmp_path, "metrics_registry.yaml", edit))


def test_a_missing_registry_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_metric_registry(tmp_path)


def test_registry_units_are_the_documented_ones() -> None:
    registry = load_metric_registry()
    assert registry.get("Revenue").unit_kind is Unit.CURRENCY  # type: ignore[union-attr]
    assert registry.get("EPSDiluted").unit_kind is Unit.PER_SHARE  # type: ignore[union-attr]
    assert registry.get("SharesBasic").unit_kind is Unit.SHARES  # type: ignore[union-attr]
    assert registry.get("GrossMargin").unit_kind is Unit.RATIO  # type: ignore[union-attr]
    assert registry.get("Employees").unit_kind is Unit.COUNT  # type: ignore[union-attr]


# ================================================================================ entity directory
@pytest.fixture(scope="module")
def directory() -> EntityDirectory:
    return load_entity_dictionary(real_registrants())


def test_the_real_sec_table_is_large_and_resolves_the_challenge_companies(
    directory: EntityDirectory,
) -> None:
    assert len(real_registrants()) > 10_000
    for ticker in ("MSFT", "AAPL", "NVDA", "TSLA", "PLTR", "TTWO"):
        found = directory.resolve_ticker(ticker)
        assert found is not None
        assert found.ticker == ticker


@pytest.mark.parametrize(
    ("raw", "ticker", "via"),
    [
        ("MSFT", "MSFT", "ticker"),
        ("320193", "AAPL", "cik"),
        ("0000320193", "AAPL", "cik"),
        ("Apple Inc.", "AAPL", "name"),
        ("Microsoft", "MSFT", "alias"),
        ("Google", "GOOGL", "alias"),
        ("Facebook", "META", "alias"),
        ("Azure", "MSFT", "product"),
        ("AWS", "AMZN", "product"),
        ("Meta Platforms, Inc.", "META", "name"),
    ],
)
def test_identifiers_names_nicknames_and_products_resolve_to_one_ticker(
    directory: EntityDirectory,
    raw: str,
    ticker: str,
    via: str,
) -> None:
    found = directory.resolve(raw)
    assert found is not None
    assert (found.ticker, found.via) == (ticker, via)


def test_a_company_with_two_tickers_resolves_to_one_canonical_id(
    directory: EntityDirectory,
) -> None:
    assert directory.canonical_ticker("GOOG") == directory.canonical_ticker("GOOGL")
    assert directory.resolve_ticker("goog") is not None


def test_a_ticker_in_lower_case_is_a_word_not_a_ticker_in_free_text(
    directory: EntityDirectory,
) -> None:
    """ "On", "A" and "Target" are words as well as symbols; free text must write the symbol in
    capitals. A tool argument is different: ``resolve_ticker`` accepts any case."""
    assert directory.resolve("msft") is not None  # an alias entry
    assert directory.resolve_ticker("msft") is not None
    assert directory.resolve("Target") is None


def test_unknown_things_resolve_to_nothing(directory: EntityDirectory) -> None:
    assert directory.resolve("") is None
    assert directory.resolve("   ") is None
    assert directory.resolve("Nonexistent Holdings Quux") is None
    assert directory.canonical_ticker(None) is None
    assert directory.canonical_ticker("ZZZZ9") is None
    assert directory.resolve_ticker("999999999999") is None


def test_a_name_two_registrants_share_resolves_to_neither() -> None:
    table = (
        Registrant("AAA", "1", "Acme Corp"),
        Registrant("BBB", "2", "ACME Inc"),
    )
    directory = load_entity_dictionary(table)
    assert directory.resolve("Acme") is None


def test_text_is_tagged_with_the_companies_it_names(directory: EntityDirectory) -> None:
    text = "Azure growth at Microsoft beat Amazon Web Services; (NASDAQ: NVDA) also rose."
    found = [(m.text, m.match.ticker, m.match.via) for m in directory.find(text)]
    assert found == [
        ("Azure", "MSFT", "product"),
        ("Microsoft", "MSFT", "alias"),
        ("Amazon Web Services", "AMZN", "product"),
        ("NVDA", "NVDA", "alias"),
    ]


def test_every_mention_indexes_the_text_exactly(directory: EntityDirectory) -> None:
    text = "Apple's iPhone and Microsoft's Windows; $TSLA and (NYSE: JPM) too."
    for mention in directory.find(text):
        assert text[mention.start : mention.end] == mention.text


def test_a_text_about_two_companies_has_no_single_entity(directory: EntityDirectory) -> None:
    assert directory.sole_entity("Azure versus AWS") is None
    assert directory.sole_entity("Azure and Windows") is not None
    assert directory.sole_entity("nothing named here") is None


def test_multi_word_registered_names_tag_text_but_lone_common_words_do_not(
    directory: EntityDirectory,
) -> None:
    assert directory.sole_entity("Eli Lilly & Co. raised guidance") is not None
    assert directory.sole_entity("we met our target and hit a quest") is None


def test_executives_come_from_a_tools_output_not_from_the_repository(
    directory: EntityDirectory,
) -> None:
    fresh = load_entity_dictionary(real_registrants())
    text = "Satya Nadella said Amy Hood agreed."
    assert fresh.find(text) == []
    assert fresh.add_executives("MSFT", ["Satya Nadella", "Amy Hood", "X"]) == 2
    tagged = [(m.text, m.match.ticker, m.match.via) for m in fresh.find(text)]
    assert tagged == [("Satya Nadella", "MSFT", "executive"), ("Amy Hood", "MSFT", "executive")]
    assert fresh.resolve("Satya Nadella") is not None


def test_a_name_registered_to_two_companies_stays_with_the_first_owner() -> None:
    fresh = load_entity_dictionary(real_registrants())
    assert fresh.add_executives("MSFT", ["Alex Morgan"]) == 1
    assert fresh.add_executives("AAPL", ["Alex Morgan"]) == 0
    assert fresh.canonical_ticker("Alex Morgan") == "MSFT"


def test_executives_for_an_unknown_company_are_ignored() -> None:
    assert load_entity_dictionary(real_registrants()).add_executives("ZZZZ9", ["Jo Smith"]) == 0


def test_a_term_belonging_to_two_companies_is_refused_at_load(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["companies"][1]["products"].append("Azure")  # Microsoft's

    directory = _edit(tmp_path, "entity_dictionary.yaml", edit)
    with pytest.raises(ConfigError, match="belongs to both"):
        load_entity_dictionary(SMALL_TABLE, directory)


def test_a_dictionary_ticker_that_is_not_a_symbol_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["companies"][0]["ticker"] = "not a ticker"

    with pytest.raises(ConfigError):
        load_entity_dictionary(SMALL_TABLE, _edit(tmp_path, "entity_dictionary.yaml", edit))


def test_the_shipped_dictionary_holds_no_executives() -> None:
    """Executive names are historical claims with no source; they come from the profile tool."""
    document = yaml.safe_load((CONFIG / "entity_dictionary.yaml").read_text(encoding="utf-8"))
    for company in document["companies"]:
        assert set(company) <= {"ticker", "aliases", "products"}


# ===================================================================================== tier table
def test_the_shipped_tier_table_has_the_corrected_e2_order() -> None:
    table = load_tier_table()
    weights = [table.weight(t) for t in range(1, 6)]
    assert weights == sorted(weights, reverse=True)
    assert table.weight(4) > table.weight(5)  # journalism outranks social media (ERROR_LOG E2)
    assert table.never_sole_source(5)
    assert not table.never_sole_source(4)


def test_a_number_resting_only_on_tier_five_does_not_meet_the_numeric_floor() -> None:
    table = load_tier_table()
    assert table.min_tier_for_numeric_claim == 4
    assert table.meets_numeric_floor(1)
    assert table.meets_numeric_floor(4)
    assert not table.meets_numeric_floor(5)


def test_filings_are_audited_or_reviewed() -> None:
    table = load_tier_table()
    assert table.attestation(DocType.FILING_10K) == "audited"
    assert table.attestation("10-Q") == "reviewed"
    assert table.attestation(DocType.EARNINGS_TRANSCRIPT) is None


def test_a_fixed_document_type_overrules_a_tools_declared_tier_and_says_so() -> None:
    decision = load_tier_table().decide(DocType.FILING_10K, 2)
    assert (decision.tier, decision.basis) == (1, "doc_type")
    assert "tool declared tier 2" in (decision.note or "")
    assert load_tier_table().decide(DocType.FILING_10K, 1).note is None
    assert load_tier_table().decide("earnings_transcript", None).tier == 3


def test_a_declared_tier_is_used_where_the_tool_knows_better() -> None:
    table = load_tier_table()
    assert table.decide(DocType.FINANCIAL_STATEMENT, 1).tier == 1  # SEC XBRL via the API
    assert table.decide(DocType.NEWS_ARTICLE, 4) == table.decide(DocType.NEWS_ARTICLE, 4)
    assert table.decide(DocType.NEWS_ARTICLE, 4).basis == "declared"


def test_an_undeclared_tier_falls_back_to_the_types_conservative_default() -> None:
    table = load_tier_table()
    undeclared = table.decide(DocType.NEWS_ARTICLE, None)
    assert (undeclared.tier, undeclared.basis) == (5, "default")
    assert table.decide(DocType.FINANCIAL_STATEMENT, None).tier == 2


def test_a_declared_tier_outside_one_to_five_is_replaced_by_the_default() -> None:
    decision = load_tier_table().decide(DocType.NEWS_ARTICLE, 9)
    assert (decision.tier, decision.basis) == (5, "default")
    assert "outside 1-5" in (decision.note or "")


def test_a_document_type_with_no_rule_is_the_lowest_tier() -> None:
    decision = load_tier_table().decide(DocType.MEMORY_RECORD, None)
    assert (decision.tier, decision.basis) == (5, "default")
    assert "no tier rule" in (decision.note or "")


def test_weights_are_configurable(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["tiers"][1]["weight"] = 0.9
        doc["tiers"][0]["weight"] = 0.95

    assert load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit)).weight(2) == 0.9


def test_weights_that_increase_with_the_tier_number_are_refused(tmp_path: Path) -> None:
    """Swapping the news and social weights would reintroduce ERROR_LOG E2."""

    def edit(doc: dict[str, Any]) -> None:
        doc["tiers"][3]["weight"], doc["tiers"][4]["weight"] = 0.2, 0.5

    with pytest.raises(ConfigError, match="must not increase"):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_a_missing_tier_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["tiers"] = doc["tiers"][:4]

    with pytest.raises(ConfigError, match="exactly 1-5"):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_a_duplicate_tier_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["tiers"][4]["tier"] = 4

    with pytest.raises(ConfigError):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


@pytest.mark.parametrize("bad_weight", [-0.1, 1.5])
def test_a_weight_outside_zero_one_is_refused(tmp_path: Path, bad_weight: float) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["tiers"][2]["weight"] = bad_weight

    with pytest.raises(ConfigError):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_a_document_type_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["doc_types"]["fixed"]["tweet"] = 1

    with pytest.raises(ConfigError, match="not a document type"):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_a_document_tier_outside_one_to_five_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["doc_types"]["fixed"]["10-K"] = 0

    with pytest.raises(ConfigError, match="outside 1-5"):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_a_document_type_listed_as_both_fixed_and_declared_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["doc_types"]["declared"]["10-K"] = 1

    with pytest.raises(ConfigError, match="both fixed and declared"):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_the_policy_must_name_a_numeric_floor(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        del doc["policy"]["min_tier_for_numeric_claim"]

    with pytest.raises(ConfigError):
        load_tier_table(_edit(tmp_path, "source_tiers.yaml", edit))


def test_the_other_loaders_still_read_the_extended_tier_file() -> None:
    """The new ``doc_types`` section must not break the memory policy or the publisher tiering."""
    from memory.policy import load_memory_policy
    from tools.search_tiers import load_publisher_tiering

    assert load_memory_policy().tier_weights[4] == load_tier_table().weight(4)
    assert load_publisher_tiering().tier_for("reuters.com").tier == 4


# ============================================================================ normalisation policy
def test_the_normalisation_policy_loads_and_every_confidence_is_a_probability() -> None:
    config = load_normalization_config()
    for value in config.confidence.model_dump().values():
        assert 0.0 <= value <= 1.0
    assert config.confidence.structured >= config.confidence.structured_derived
    assert (
        config.confidence.rule_figure < config.confidence.llm_figure < config.confidence.structured
    )


def test_a_confidence_above_one_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["confidence"]["structured"] = 1.2

    with pytest.raises(ConfigError):
        load_normalization_config(_edit(tmp_path, "normalization.yaml", edit))


def test_an_unknown_policy_key_is_refused(tmp_path: Path) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["units"]["mystery"] = 1

    with pytest.raises(ConfigError):
        load_normalization_config(_edit(tmp_path, "normalization.yaml", edit))


def test_a_malformed_yaml_file_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "normalization.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_normalization_config(tmp_path)


def test_a_yaml_file_that_is_not_a_mapping_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "normalization.yaml").write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_normalization_config(tmp_path)
