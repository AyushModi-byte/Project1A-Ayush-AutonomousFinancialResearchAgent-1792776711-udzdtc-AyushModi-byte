"""Copyright hygiene and fallback policy: what may be stored, quoted, and what a fallback costs.

Both policies are data a person reviews (``config/transcript_sources.yaml``,
``config/fallbacks.yaml``); these tests pin the shipped values' *shape and ordering* and the
loaders' refusal of malformed files. The numbers themselves are policy defaults, not measurements
(TD-049).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ara.errors import ConfigError
from ara.fallbacks import FallbacksConfig, load_fallbacks
from tools.transcript_models import ALL_SOURCES, RightsNotice
from tools.transcript_parse import parse_transcript, words_in
from tools.transcript_rights import (
    TranscriptSources,
    excerpt,
    load_transcript_sources,
    storable_chunks,
    within_limit,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "earnings_transcript"
RESTRICTED = RightsNotice(
    basis="issuer_published", store_full_text=False, max_quote_words=10, note="n"
)
OPEN = RightsNotice(basis="public_record", store_full_text=True, max_quote_words=None, note="n")


@pytest.fixture(scope="module")
def sources() -> TranscriptSources:
    return load_transcript_sources()


# =========================================================================== the shipped policy
def test_every_source_in_the_chain_states_its_rights(sources: TranscriptSources) -> None:
    for source in ALL_SOURCES:
        notice = sources.rights_for(source)
        assert notice.basis
        assert notice.note


def test_third_party_and_issuer_text_may_not_be_stored_whole_but_sec_filings_may(
    sources: TranscriptSources,
) -> None:
    assert not sources.rights_for("fmp").store_full_text
    assert not sources.rights_for("web").store_full_text
    assert not sources.rights_for("memory").store_full_text
    assert sources.rights_for("sec_filings").store_full_text
    assert sources.rights_for("sec_filings").basis == "public_record"


def test_every_copyrighted_source_has_a_quote_limit_and_the_public_record_has_none(
    sources: TranscriptSources,
) -> None:
    for source in ("fmp", "web", "memory"):
        assert sources.rights_for(source).max_quote_words == 75
    assert sources.rights_for("sec_filings").max_quote_words is None


def test_only_the_reviewed_issuer_page_is_allowed_and_it_is_scoped_to_its_ticker(
    sources: TranscriptSources,
) -> None:
    (entry,) = sources.allowed_pages("msft")
    assert (entry.ticker, entry.host) == ("MSFT", "www.microsoft.com")
    assert entry.basis == "issuer_published"
    assert sources.allowed_pages("AAPL") == ()
    assert sources.allowed_pages("NVDA") == ()


def test_third_party_transcript_sites_are_recorded_as_not_cleared(
    sources: TranscriptSources,
) -> None:
    domains = {r.domain for r in sources.web.review_needed}
    assert {"fool.com", "seekingalpha.com", "finance.yahoo.com"} <= domains
    allowed_hosts = {a.host for a in sources.web.allow}
    assert not any(d in h for d in domains for h in allowed_hosts)
    assert all(r.reason for r in sources.web.review_needed)


def test_the_url_template_formats_to_the_issuers_page_for_a_fiscal_quarter(
    sources: TranscriptSources,
) -> None:
    (entry,) = sources.allowed_pages("MSFT")
    assert entry.url_templates[0].format(fy=2026, q=4) == (
        "https://www.microsoft.com/en-us/investor/events/fy-2026/earnings-fy-2026-q4"
    )


def test_turning_the_web_off_removes_every_allowed_page(sources: TranscriptSources) -> None:
    off = sources.model_copy(update={"web": sources.web.model_copy(update={"enabled": False})})
    assert off.allowed_pages("MSFT") == ()


# =========================================================================== excerpt / storable
def test_an_excerpt_within_the_limit_is_whole_and_cited() -> None:
    out = excerpt("Revenue grew nine percent.", 75, citation="MSFT FY2026Q4, Q&A 2")
    assert out == "“Revenue grew nine percent.” (MSFT FY2026Q4, Q&A 2)"


def test_an_excerpt_over_the_limit_is_cut_at_a_word_and_visibly_marked() -> None:
    text = " ".join(f"w{i}" for i in range(200))
    out = excerpt(text, 10, citation="c")
    body = out.removeprefix("“").split("”")[0]
    assert body.endswith("[...]")
    assert words_in(body.removesuffix(" [...]")) == 10
    assert "w10" not in body


def test_an_excerpt_with_no_limit_is_never_cut() -> None:
    text = " ".join(["word"] * 500)
    out = excerpt(text, None, citation="SEC 10-Q")
    assert "[...]" not in out
    assert words_in(out) >= 500


def test_an_excerpt_collapses_whitespace_so_a_line_break_is_not_quoted() -> None:
    assert "\n" not in excerpt("one\ntwo   three", 75, citation="c")


@pytest.mark.parametrize("citation", ["", "   ", "\n"])
def test_an_uncited_excerpt_is_refused(citation: str) -> None:
    with pytest.raises(ConfigError, match="citation"):
        excerpt("text", 75, citation=citation)


def test_storable_chunks_follow_the_rights_of_the_source() -> None:
    chunks = parse_transcript((FIXTURES / "plain_content.txt").read_text(encoding="utf-8")).chunks
    assert chunks
    assert storable_chunks(chunks, OPEN) == chunks
    assert storable_chunks(chunks, RESTRICTED) == ()


def test_within_limit_compares_words_to_the_sources_limit() -> None:
    assert within_limit(" ".join(["w"] * 10), RESTRICTED)
    assert not within_limit(" ".join(["w"] * 11), RESTRICTED)
    assert within_limit(" ".join(["w"] * 10_000), OPEN)


# =========================================================================== the loader
def _write(tmp_path: Path, document: object) -> Path:
    path = tmp_path / "transcript_sources.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def _valid() -> dict[str, object]:
    notice = {"basis": "b", "store_full_text": False, "max_quote_words": 5, "note": "n"}
    return {
        "version": 1,
        "rights": dict.fromkeys(ALL_SOURCES, notice),
        "web": {"enabled": True, "allow": [], "review_needed": []},
    }


def test_a_minimal_valid_file_loads(tmp_path: Path) -> None:
    loaded = load_transcript_sources(_write(tmp_path, _valid()))
    assert loaded.rights_for("fmp").max_quote_words == 5
    assert loaded.allowed_pages("MSFT") == ()


def test_a_source_with_no_stated_rights_is_a_config_error(tmp_path: Path) -> None:
    document = _valid()
    del document["rights"]["web"]  # type: ignore[attr-defined]
    loaded = load_transcript_sources(_write(tmp_path, document))
    with pytest.raises(ConfigError, match="states no rights"):
        loaded.rights_for("web")


def _with_entry(**changes: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "ticker": "MSFT",
        "label": "L",
        "host": "www.example.com",
        "path_prefix": "/ir/",
        "basis": "issuer_published",
        "url_templates": ["https://www.example.com/ir/fy-{fy}/q{q}"],
    }
    entry.update(changes)
    document = _valid()
    document["web"] = {"enabled": True, "allow": [entry], "review_needed": []}
    return document


@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"url_templates": ["https://evil.example/ir/fy-{fy}/q{q}"]}, "is not under"),
        ({"url_templates": ["https://www.example.com/other/fy-{fy}/q{q}"]}, "is not under"),
        ({"url_templates": ["https://www.example.com/ir/fixed-page"]}, "must contain"),
        ({"url_templates": ["https://www.example.com/ir/fy-{fy}/only"]}, "must contain"),
        ({"url_templates": []}, "at least 1"),
        ({"surprise": 1}, "Extra inputs"),
    ],
)
def test_a_url_template_that_leaves_the_reviewed_path_is_refused(
    tmp_path: Path, changes: dict[str, object], fragment: str
) -> None:
    with pytest.raises(ConfigError, match=fragment):
        load_transcript_sources(_write(tmp_path, _with_entry(**changes)))


def test_a_missing_or_unparseable_policy_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_transcript_sources(tmp_path / "absent.yaml")
    broken = tmp_path / "broken.yaml"
    broken.write_text("rights: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_transcript_sources(broken)


# =========================================================================== fallbacks.yaml
@pytest.fixture(scope="module")
def fallbacks() -> FallbacksConfig:
    return load_fallbacks()


def test_the_primary_costs_nothing_and_every_other_step_costs_something(
    fallbacks: FallbacksConfig,
) -> None:
    assert fallbacks.penalty("earnings_transcript", "fmp") == 0.0
    for step in ("web", "sec_filings", "memory"):
        assert 0.0 < fallbacks.penalty("earnings_transcript", step) < 1.0


def test_a_substitute_that_is_not_a_transcript_costs_more_than_a_verbatim_one(
    fallbacks: FallbacksConfig,
) -> None:
    """The ordering is the policy: another route to a transcript < memory < a different document."""
    web = fallbacks.penalty("earnings_transcript", "web")
    memory = fallbacks.penalty("earnings_transcript", "memory")
    sec = fallbacks.penalty("earnings_transcript", "sec_filings")
    assert 0.0 < web < memory < sec


def test_every_source_in_the_default_chain_has_a_configured_penalty(
    fallbacks: FallbacksConfig,
) -> None:
    for source in ALL_SOURCES:
        fallbacks.penalty("earnings_transcript", source)


@pytest.mark.parametrize(("chain", "step"), [("earnings_transcript", "bing"), ("nope", "fmp")])
def test_a_step_with_no_configured_penalty_is_an_error_not_a_free_fallback(
    fallbacks: FallbacksConfig, chain: str, step: str
) -> None:
    with pytest.raises(ConfigError, match="no penalty"):
        fallbacks.penalty(chain, step)


@pytest.mark.parametrize(
    ("document", "fragment"),
    [
        (
            {"version": 1, "chains": {"c": {"s": {"penalty": 1.5, "note": "n"}}}},
            "less than or equal",
        ),
        (
            {"version": 1, "chains": {"c": {"s": {"penalty": -0.1, "note": "n"}}}},
            "greater than or equal",
        ),
        ({"version": 1, "chains": {"c": {"s": {"penalty": 0.1}}}}, "Field required"),
        ({"version": 1, "chains": {}}, "at least 1"),
        ({"version": 1}, "Field required"),
    ],
)
def test_a_malformed_fallback_file_is_refused_with_where(
    tmp_path: Path, document: dict[str, object], fragment: str
) -> None:
    path = tmp_path / "fallbacks.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ConfigError, match=fragment):
        load_fallbacks(path)
