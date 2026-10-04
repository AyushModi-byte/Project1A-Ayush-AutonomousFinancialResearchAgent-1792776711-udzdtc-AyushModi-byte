"""Publisher → source-tier mapping (P09; PRD section 34; ADR-038).

The shipped table is tested as data (a row per publisher the acceptance criteria care about), and
the loader is tested against hostile files, because ``config/source_tiers.yaml`` is hand-edited
and a silently wrong tier would flow into every citation.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ara.errors import ConfigError
from tools.search_tiers import PublisherTiering, TierDecision, load_publisher_tiering


@pytest.fixture(scope="module")
def tiering() -> PublisherTiering:
    return load_publisher_tiering()


# =========================================================================== the shipped table
@pytest.mark.parametrize(
    ("host", "tier", "basis"),
    [
        ("sec.gov", 1, "mapped"),
        ("www.sec.gov", 1, "mapped"),
        ("financialmodelingprep.com", 2, "mapped"),
        ("businesswire.com", 3, "mapped"),
        ("prnewswire.com", 3, "mapped"),
        ("reuters.com", 4, "mapped"),
        ("uk.reuters.com", 4, "mapped"),
        ("bloomberg.com", 4, "mapped"),
        ("ft.com", 4, "mapped"),
        ("wsj.com", 4, "mapped"),
        ("cnbc.com", 4, "mapped"),
        ("finance.yahoo.com", 4, "mapped"),
        ("bbc.co.uk", 4, "mapped"),
        ("www.theglobeandmail.com", 4, "mapped"),
        ("abcnews.go.com", 4, "mapped"),
        ("go.com", 5, "unclassified"),  # a listed subdomain does not promote its parent
        ("microsoft.com", 5, "unclassified"),  # issuer-owned: unknowable here, TD-045
        ("autos.yahoo.com", 5, "unclassified"),  # only finance.yahoo.com is listed
        ("reddit.com", 5, "mapped"),
        ("old.reddit.com", 5, "mapped"),
        ("x.com", 5, "mapped"),
        ("stocktwits.com", 5, "mapped"),
        ("seekingalpha.com", 5, "mapped"),
        ("investor.apple.com", 3, "heuristic"),
        ("investors.nvidia.com", 3, "heuristic"),
        ("ir.tesla.com", 3, "heuristic"),
        ("randomblog.example", 5, "unclassified"),
        ("teslaoracle.com", 5, "unclassified"),
    ],
)
def test_the_shipped_table_maps_each_publisher(
    tiering: PublisherTiering, host: str, tier: int, basis: str
) -> None:
    decision = tiering.tier_for(host)
    assert (decision.tier, decision.basis) == (tier, basis)


def test_major_news_outranks_social_media_the_corrected_e2_hierarchy(
    tiering: PublisherTiering,
) -> None:
    """ERROR_LOG E2: the source document had these inverted. Lower number = more reliable."""
    assert tiering.tier_for("reuters.com").tier < tiering.tier_for("reddit.com").tier
    assert tiering.tier_for("sec.gov").tier < tiering.tier_for("reuters.com").tier
    assert tiering.tier_for("businesswire.com").tier < tiering.tier_for("reuters.com").tier


def test_an_unlisted_domain_is_conservatively_unverified_and_says_it_was_a_default(
    tiering: PublisherTiering,
) -> None:
    decision = tiering.tier_for("never-heard-of-it.example")
    assert decision == TierDecision(5, "unclassified", None)


def test_the_match_is_on_the_domain_suffix_not_a_substring(tiering: PublisherTiering) -> None:
    """``notreuters.com`` and ``reuters.com.evil.example`` must not inherit Reuters' tier."""
    assert tiering.tier_for("notreuters.com").basis == "unclassified"
    assert tiering.tier_for("reuters.com.evil.example").basis == "unclassified"
    assert tiering.tier_for("sec.gov.example").basis == "unclassified"


def test_a_matching_host_is_case_and_dot_insensitive(tiering: PublisherTiering) -> None:
    assert tiering.tier_for("Reuters.COM.").tier == 4


def test_every_listed_domain_is_in_exactly_one_tier_and_well_formed(
    tiering: PublisherTiering,
) -> None:
    listed = tiering.listed
    assert len(listed) >= 40
    for domain, tier in listed.items():
        assert domain == domain.lower()
        assert "." in domain
        assert "/" not in domain
        assert 1 <= tier <= 5
    assert len(set(listed)) == len(listed)


def test_the_mapped_tiers_agree_with_the_tier_definitions_in_the_same_file() -> None:
    """The ``tiers`` block and ``web_publishers`` live in one file and must describe one scale."""
    path = Path(__file__).resolve().parents[2] / "config" / "source_tiers.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    defined = {entry["tier"] for entry in document["tiers"]}
    used = set(document["web_publishers"]["domains"])
    assert used == defined, "every tier must be reachable, and none invented"
    assert document["web_publishers"]["default_tier"] == max(defined)


# =========================================================================== longest match
def test_the_longest_matching_domain_wins() -> None:
    tiering = PublisherTiering(
        default_tier=5, domains={"example.com": 4, "blog.example.com": 5, "sec.example.com": 1}
    )
    assert tiering.tier_for("blog.example.com").tier == 5
    assert tiering.tier_for("x.blog.example.com").tier == 5
    assert tiering.tier_for("sec.example.com").tier == 1
    assert tiering.tier_for("www.example.com").tier == 4


def test_a_listed_domain_beats_the_investor_relations_heuristic() -> None:
    tiering = PublisherTiering(
        default_tier=5, domains={"investor.example.org": 5}, management_prefixes=("investor.",)
    )
    assert tiering.tier_for("investor.example.org") == TierDecision(
        5, "mapped", "investor.example.org"
    )
    assert tiering.tier_for("investor.other.org").basis == "heuristic"


# =========================================================================== the loader
def _write(tmp_path: Path, section: object) -> Path:
    path = tmp_path / "source_tiers.yaml"
    path.write_text(yaml.safe_dump({"web_publishers": section}), encoding="utf-8")
    return path


def _valid(**changes: object) -> dict[str, object]:
    section: dict[str, object] = {"default_tier": 5, "domains": {4: ["reuters.com"]}}
    section.update(changes)
    return section


def test_a_valid_file_loads(tmp_path: Path) -> None:
    loaded = load_publisher_tiering(_write(tmp_path, _valid()))
    assert loaded.tier_for("reuters.com").tier == 4


@pytest.mark.parametrize(
    ("section", "fragment"),
    [
        (
            _valid(domains={4: ["reuters.com"], 5: ["reuters.com"]}),
            "listed under tier 4 and tier 5",
        ),
        (_valid(domains={4: ["Reuters.com"]}), "bare lower-case domain"),
        (_valid(domains={4: ["https://reuters.com"]}), "bare lower-case domain"),
        (_valid(domains={4: ["reuters.com/markets"]}), "bare lower-case domain"),
        (_valid(domains={4: ["localhost"]}), "bare lower-case domain"),
        (_valid(domains={6: ["reuters.com"]}), "outside 1-5"),
        (_valid(domains={0: ["reuters.com"]}), "outside 1-5"),
        (_valid(default_tier=9), "less than or equal to 5"),
        (_valid(default_tier=0), "greater than or equal to 1"),
        (_valid(extra_key=1), "Extra inputs"),
    ],
)
def test_a_malformed_table_fails_at_load_time(
    tmp_path: Path, section: dict[str, object], fragment: str
) -> None:
    with pytest.raises(ConfigError, match=fragment):
        load_publisher_tiering(_write(tmp_path, section))


def test_a_missing_section_is_a_config_error_not_a_silent_default(tmp_path: Path) -> None:
    path = tmp_path / "source_tiers.yaml"
    path.write_text("tiers: {}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="web_publishers"):
        load_publisher_tiering(path)


def test_a_missing_or_unparseable_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_publisher_tiering(tmp_path / "absent.yaml")
    broken = tmp_path / "broken.yaml"
    broken.write_text("web_publishers: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_publisher_tiering(broken)
