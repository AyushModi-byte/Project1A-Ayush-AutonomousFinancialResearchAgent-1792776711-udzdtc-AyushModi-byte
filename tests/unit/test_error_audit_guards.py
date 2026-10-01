"""Guards for the seven confirmed Error Audit findings (P03).

Each confirmed error in `ERROR_LOG.md` has at least one test here. The point is not to re-prove the
audit — the evidence lives in the log — but to make the *wrong* value fail the build if it ever
reappears, whether through a careless edit, a later prompt reading the source document directly, or
a future contributor "correcting" a correction.

The tests read the machine-readable registry (`config/error_audit_corrections.yaml`) and the real
config files, so a guard breaks when the artefact changes rather than when a copy of it drifts.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.check_ledger import check_all, parse_error_log, parse_ledger

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CORRECTIONS_PATH = REPO_ROOT / "config" / "error_audit_corrections.yaml"
TIERS_PATH = REPO_ROOT / "config" / "source_tiers.yaml"
LEDGER_PATH = REPO_ROOT / "docs" / "ERROR_AUDIT_LEDGER.md"
LOG_PATH = REPO_ROOT / "ERROR_LOG.md"

#: Matches a dimension bound to a numeric literal, in plain, annotated or mapping form.
#: Deliberately narrow: `max_output_tokens: int = 1024` is a token budget, not a dimension.
_DIMENSION_LITERAL = re.compile(
    r"(?:dimension|dimensions|embedding_dim|embed_dim|n_dims|vector_size|embedding_size)"
    r"(?:(?:\s*:\s*[^=\n]+)?\s*=\s*\(?\s*\d+|\s*:\s*\d+)",
    re.IGNORECASE,
)

#: The seven confirmed errors. A test asserts this list matches the registry, so adding an eighth
#: error (or dropping one) forces an explicit decision here.
CONFIRMED_ERROR_IDS = ("E1", "E2", "E3", "E4", "E5", "E6", "E7")


def _load(path: Path) -> dict[str, Any]:
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict), f"{path} must contain a mapping"
    return parsed


@pytest.fixture(scope="module")
def corrections() -> dict[str, Any]:
    """The corrections registry."""
    return _load(CORRECTIONS_PATH)


@pytest.fixture(scope="module")
def by_id(corrections: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Corrections keyed by error ID."""
    return {str(entry["id"]): entry for entry in corrections["corrections"]}


@pytest.fixture(scope="module")
def tiers() -> dict[str, Any]:
    """The source-reliability tier configuration."""
    return _load(TIERS_PATH)


# --------------------------------------------------------------------------- registry integrity
def test_registry_holds_exactly_the_confirmed_errors(by_id: dict[str, dict[str, Any]]) -> None:
    assert tuple(sorted(by_id, key=lambda name: int(name[1:]))) == CONFIRMED_ERROR_IDS


def test_every_correction_states_what_was_wrong_and_what_is_right(
    by_id: dict[str, dict[str, Any]],
) -> None:
    for error_id, entry in by_id.items():
        assert entry["wrong"].strip(), f"{error_id}: no `wrong` text"
        assert entry["correct"].strip(), f"{error_id}: no `correct` text"
        assert entry["wrong"].strip() != entry["correct"].strip(), f"{error_id}: identical"


def test_every_correction_has_a_guard_of_a_known_kind(by_id: dict[str, dict[str, Any]]) -> None:
    for error_id, entry in by_id.items():
        assert entry["guard_kind"] in {"config", "code", "spec", "test"}, error_id
        assert entry["guard"].strip(), f"{error_id}: guard not described"


def test_every_correction_names_a_recheck_prompt(by_id: dict[str, dict[str, Any]]) -> None:
    """P16, P38 and P56 re-check that nothing regressed, so each entry must say where."""
    for error_id, entry in by_id.items():
        recheck = entry.get("recheck_in") or []
        assert recheck, f"{error_id}: no recheck_in"
        assert "P56" in recheck, f"{error_id}: the final audit (P56) must re-check it"


def test_externally_evidenced_corrections_carry_a_url_and_a_date(
    by_id: dict[str, dict[str, Any]],
) -> None:
    for error_id, entry in by_id.items():
        if entry.get("evidence_kind") != "external":
            continue
        urls = entry.get("evidence_urls") or []
        assert urls, f"{error_id}: external evidence without a URL"
        assert all(str(url).startswith("https://") for url in urls), error_id
        assert entry.get("retrieved_on") == "2026-10-01", f"{error_id}: no retrieval date"


def test_residual_candidates_are_recorded_with_confidence(corrections: dict[str, Any]) -> None:
    residuals = corrections["residual_candidates"]
    assert len(residuals) >= 1
    for entry in residuals:
        for key in ("id", "claim", "assessment", "confidence", "why_not_selected"):
            assert entry.get(key), f"{entry.get('id')}: missing `{key}`"


# --------------------------------------------------------------------------- E1
def test_e1_memory_utilisation_is_a_ratio_not_a_product(by_id: dict[str, dict[str, Any]]) -> None:
    """The source document says AB-4 is memory_hits *multiplied by* total_api_calls."""
    entry = by_id["E1"]
    assert entry["correct_expression"] == "memory_hits / total_external_api_calls"
    assert "*" in entry["wrong_expression"]
    assert "/" not in entry["wrong_expression"]


def test_e1_counterexample_shows_why_the_product_is_wrong() -> None:
    """A low-memory, high-API run must score badly. The product scores it brilliantly."""
    memory_hits, api_calls = 1, 100
    correct = memory_hits / api_calls
    wrong = memory_hits * api_calls
    assert correct < 0.3, "the ratio correctly fails the >=0.3 target"
    assert wrong > 0.3, "the product wrongly passes it"
    # And the product rewards *more* external calls, inverting the metric's purpose.
    assert (memory_hits * (api_calls + 50)) > wrong


def test_e1_prd_defines_the_metric_as_a_division() -> None:
    text = (REPO_ROOT / "PRD.md").read_text(encoding="utf-8")
    assert "memory_hits / total_external_api_calls" in text
    assert "memory_hits * total" not in text
    assert "memory_hits multiplied by" not in text


# --------------------------------------------------------------------------- E2
def test_e2_news_outranks_social_media(tiers: dict[str, Any]) -> None:
    """The source document ranked social media above edited journalism."""
    ranks = {entry["id"]: entry["tier"] for entry in tiers["tiers"]}
    weights = {entry["id"]: entry["weight"] for entry in tiers["tiers"]}
    assert ranks["professional_journalism"] < ranks["crowd_sourced"]
    assert weights["professional_journalism"] > weights["crowd_sourced"]


def test_e2_tier_numbers_are_contiguous_and_weights_strictly_decrease(
    tiers: dict[str, Any],
) -> None:
    entries = tiers["tiers"]
    assert [entry["tier"] for entry in entries] == list(range(1, len(entries) + 1))
    weights = [entry["weight"] for entry in entries]
    assert weights == sorted(weights, reverse=True)
    assert len(set(weights)) == len(weights), "two tiers with equal weight are not a hierarchy"


def test_e2_regulatory_filings_rank_first_and_crowd_sourced_last(tiers: dict[str, Any]) -> None:
    entries = tiers["tiers"]
    assert entries[0]["id"] == "regulatory_filing"
    assert entries[-1]["id"] == "crowd_sourced"
    assert entries[-1]["never_sole_source"] is True


def test_e2_tier_config_distinguishes_audited_from_reviewed_filings(tiers: dict[str, Any]) -> None:
    """Ledger A-40: the 10-K is audited, the 10-Q is reviewed. Tier 1 records the difference."""
    tier_one = tiers["tiers"][0]
    assert tier_one["audited_subtypes"] == ["10-K"]
    assert tier_one["reviewed_subtypes"] == ["10-Q"]


def test_e2_policy_does_not_decide_conflicts_on_tier_alone(tiers: dict[str, Any]) -> None:
    policy = tiers["policy"]
    assert set(policy["apply_tier_rule_after"]) == {"comparability", "temporal", "restatement"}
    assert policy["averaging_allowed"] is False


# --------------------------------------------------------------------------- E3
def test_e3_scap_predates_dodd_frank(by_id: dict[str, dict[str, Any]]) -> None:
    """The document claimed SCAP ran in 2007 "following the Dodd-Frank Act"."""
    facts = by_id["E3"]["facts"]
    assert facts["scap_year"] == 2009
    assert str(facts["scap_results_announced"]) == "2009-05-07"
    assert str(facts["dodd_frank_enacted"]) == "2010-07-21"
    assert str(facts["scap_results_announced"]) < str(facts["dodd_frank_enacted"]), (
        "SCAP concluded before Dodd-Frank existed, so it cannot have followed it"
    )


def test_e3_dodd_frank_public_law_number(by_id: dict[str, dict[str, Any]]) -> None:
    assert by_id["E3"]["facts"]["dodd_frank_public_law"] == "111-203"


def test_e3_eba_did_not_exist_in_2007(by_id: dict[str, dict[str, Any]]) -> None:
    facts = by_id["E3"]["facts"]
    assert str(facts["eba_operational_from"]) == "2011-01-01"
    assert int(str(facts["eba_operational_from"])[:4]) > 2007


# --------------------------------------------------------------------------- E4
def test_e4_indian_annual_return_is_not_form_20f(by_id: dict[str, dict[str, Any]]) -> None:
    """The document said Indian companies file Form 20-F with the MCA."""
    facts = by_id["E4"]["facts"]
    assert facts["india_annual_return_form"] == "MGT-7"
    assert facts["india_annual_return_small_company_form"] == "MGT-7A"
    assert facts["india_financial_statements_form"] == "AOC-4"
    assert "20-F" not in facts["india_annual_return_form"]
    assert "20-F" not in facts["india_financial_statements_form"]


def test_e4_form_20f_belongs_to_the_us_sec(by_id: dict[str, dict[str, Any]]) -> None:
    facts = by_id["E4"]["facts"]
    assert facts["form_20f_jurisdiction"] == "US SEC"
    assert facts["form_20f_filer"] == "foreign private issuer"


def test_e4_cites_the_statutory_sections(by_id: dict[str, dict[str, Any]]) -> None:
    facts = by_id["E4"]["facts"]
    assert "s.92" in facts["india_annual_return_section"]
    assert "s.137" in facts["india_financial_statements_section"]


# --------------------------------------------------------------------------- E5
def test_e5_embedding_dimensions_are_recorded_correctly(by_id: dict[str, dict[str, Any]]) -> None:
    """The document gave text-embedding-3-large as 1024 dimensions; it is 3072."""
    facts = by_id["E5"]["facts"]
    assert facts["text_embedding_3_large_dimensions"] == 3072
    assert facts["text_embedding_3_small_dimensions"] == 1536
    assert (
        facts["text_embedding_3_large_dimensions"] > facts["text_embedding_3_small_dimensions"]
    ), "the large model cannot emit fewer dimensions than the small one"
    assert facts["all_minilm_l6_v2_dimensions"] == 384


def test_e5_no_dimension_literal_is_assigned_in_production_code() -> None:
    """ADR-004: the dimension comes from the model, so no code path may name one.

    The check targets the actual risk — a *dimension* bound to a literal — rather than every
    occurrence of a number that happens to look like one. ``max_output_tokens=1024`` is a token
    budget and must not trip this guard; ``dimension = 1024`` must.
    """
    offenders: list[str] = []
    for package in ("ara", "agent", "memory", "synthesis", "verification", "tools", "evaluation"):
        for path in (REPO_ROOT / package).rglob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if _DIMENSION_LITERAL.search(code):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}: {line.strip()}")
    assert not offenders, (
        "an embedding dimension is bound to a literal, which is how the source document's "
        "wrong value (1024) would enter: " + "; ".join(offenders)
    )


@pytest.mark.parametrize(
    ("line", "flagged"),
    [
        ("dimension = 1024", True),
        ("self._dimension = 1536", True),
        ("EMBED_DIM: int = 384", True),
        ("vector_size=3072,", True),
        ("max_output_tokens: int = 1024,", False),
        ("timeout_s: float = 60.0", False),
        ("self._dimension = int(reported)", False),
        ("dimension: int", False),
    ],
)
def test_e5_dimension_guard_catches_what_it_should(line: str, flagged: bool) -> None:
    """The guard above must not pass vacuously: check it on known-bad and known-good lines."""
    assert bool(_DIMENSION_LITERAL.search(line)) is flagged


def test_e5_embedder_reads_the_dimension_from_the_model() -> None:
    source = (REPO_ROOT / "memory" / "embeddings.py").read_text(encoding="utf-8")
    assert "get_sentence_embedding_dimension" in source
    assert "never assumes one" in source, "the error path must refuse to guess a dimension"


# --------------------------------------------------------------------------- E6
def test_e6_fmp_transcripts_are_not_free(by_id: dict[str, dict[str, Any]]) -> None:
    """The document said the FMP free tier covers earnings transcripts; it returns HTTP 402."""
    facts = by_id["E6"]["facts"]
    assert facts["fmp_transcripts_free"] is False
    assert facts["fmp_transcript_status_code"] == 402
    assert facts["fmp_requests_per_day"] == 250
    # The rest of the sentence was right, and the guard must not overcorrect.
    assert facts["fmp_analyst_estimates_free"] is True
    assert facts["fmp_statements_free"] is True


def test_e6_api_viability_documents_the_restriction() -> None:
    text = (REPO_ROOT / "docs" / "API_VIABILITY.md").read_text(encoding="utf-8")
    assert "402" in text
    assert "Restricted Endpoint" in text


def test_e6_budget_config_meters_fmp() -> None:
    """A provider ARA-1 depends on must be metered, or the 250/day cap is unenforceable."""
    budgets = _load(REPO_ROOT / "config" / "budgets.yaml")
    assert budgets["providers"]["fmp"]["requests_per_day"] == 250


# --------------------------------------------------------------------------- E7
def test_e7_unlock_schedule_conflicts_are_recorded(by_id: dict[str, dict[str, Any]]) -> None:
    """Challenges expect tools that the unlock ladder grants only after those challenges."""
    conflicts = by_id["E7"]["facts"]["conflicts"]
    assert len(conflicts) == 3
    tools = {item["tool"] for item in conflicts}
    assert tools == {"earnings_transcript", "peer_comparison", "calculation_engine"}
    for item in conflicts:
        assert item["expected_in_challenge"] <= item["unlocked_after_challenge"], (
            f"{item['tool']}: this is only a conflict if the tool is needed no later "
            "than it is unlocked"
        )


def test_e7_resolution_keeps_unlocks_as_configuration(by_id: dict[str, dict[str, Any]]) -> None:
    entry = by_id["E7"]
    assert "unlock_after" in entry["correct"] or "unlock_after" in entry["guard"]
    assert entry["guard_kind"] == "config"


# --------------------------------------------------------------------------- artefact agreement
def test_ledger_has_no_unresolved_claims() -> None:
    """The acceptance criterion for P03: `scripts/check_ledger.py` reports zero unresolved."""
    report = check_all(REPO_ROOT)
    assert report.unresolved == []
    assert report.problems == []
    assert report.summary_mismatches == []
    assert report.ok


def test_ledger_covers_every_part_of_the_source_document() -> None:
    rows = parse_ledger(LEDGER_PATH.read_text(encoding="utf-8"))
    prefixes = {row.claim_id.split("-")[0] for row in rows}
    assert {"A", "B", "C", "D", "E", "F", "APP"} <= prefixes, (
        "the audit must cover Parts A-F and the appendix"
    )
    assert len(rows) >= 100, "a 71-page document yields more checkable claims than this"


def test_every_logged_error_has_all_nine_required_fields() -> None:
    """PRD §86 names the nine fields each entry must carry."""
    entries = parse_error_log(LOG_PATH.read_text(encoding="utf-8"))
    assert set(entries) == set(CONFIRMED_ERROR_IDS)
    required = (
        "Location",
        "Original claim",
        "Verification method",
        "Why incorrect",
        "Correct version",
        "Evidence",
        "Implementation impact",
        "Guard",
        "Resolution status",
    )
    for error_id, fields in entries.items():
        missing = [name for name in required if name not in fields]
        assert not missing, f"{error_id} is missing {missing}"


def test_logged_errors_are_all_resolved() -> None:
    entries = parse_error_log(LOG_PATH.read_text(encoding="utf-8"))
    for error_id, fields in entries.items():
        assert "RESOLVED" in fields["Resolution status"], f"{error_id} is not resolved"


def test_error_log_reports_residual_uncertainty_honestly() -> None:
    """CLAUDE.md §0.4 and PRD §86: report residual uncertainty rather than forcing the count."""
    text = LOG_PATH.read_text(encoding="utf-8")
    assert "Residual candidates" in text
    assert "residual uncertainty" in text.lower()
    assert "R10" in text, "all ten residual candidates must be listed"


def test_ledger_error_rows_map_to_seven_distinct_errors() -> None:
    rows = parse_ledger(LEDGER_PATH.read_text(encoding="utf-8"))
    error_rows = [row.claim_id for row in rows if row.status == "ERROR"]
    # Nine rows, because E3 spans two claims (A-47, A-48) and E7 spans two (B-06, B-07).
    assert len(error_rows) == 9
    assert len(CONFIRMED_ERROR_IDS) == 7
