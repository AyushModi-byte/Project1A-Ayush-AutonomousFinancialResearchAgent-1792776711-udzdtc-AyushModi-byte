"""Tests for the fault-injection harness (:mod:`agent.fault_injection`; PRD §73).

The two P06 acceptance criteria are:

* :func:`test_a_fixed_seed_produces_an_identical_fault_sequence` — injecting at 50% with a fixed
  seed gives the same sequence every run;
* :func:`test_an_injected_fault_is_distinguishable_from_a_real_one_in_a_trace` — a reader can tell a
  rehearsed failure from a real one.

Everything else defends two things that are easy to get quietly wrong. First, that the harness is
**off unless configured**: a production-visible injector able to fire by accident would be worse
than no injector. Second, that an injected failure is shaped *exactly* like a real one — same
``ErrorClass``, same ``AttemptOutcome`` — because a rehearsal producing a differently-shaped failure
would rehearse nothing.
"""

from __future__ import annotations

import io
import json
import random
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent.fault_injection import (
    INJECTED_MARKER,
    FaultConfig,
    FaultInjector,
    FaultKind,
    FaultRule,
    load_fault_config,
)
from ara.errors import ConfigError
from ara.ids import IdFactory
from ara.logging import configure_logging
from ara.models.enums import (
    AttemptOutcome,
    ErrorClass,
    SpanKind,
    SpanStatus,
    ToolStatus,
)
from ara.tracing import Tracer
from tests.faults.helpers import CountingRunner, binomial_tolerance
from tests.fixtures.tools import FakeClock

ARGS = {"message": "hi"}


@pytest.fixture
def log_stream() -> io.StringIO:
    """Configure JSON logging to an in-memory stream, as tests/unit/test_logging.py does."""
    stream = io.StringIO()
    configure_logging(level="DEBUG", json_output=True, stream=stream)
    return stream


def emitted(stream: io.StringIO) -> list[dict[str, Any]]:
    """Parse every JSON line written to ``stream``."""
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


#: Expected (ErrorClass, AttemptOutcome) for each of the seven fault kinds. Written out rather than
#: derived, so this table is an independent statement of the contract: if the production mapping
#: changes, this disagrees rather than agreeing by construction.
EXPECTED: dict[FaultKind, tuple[ErrorClass, AttemptOutcome]] = {
    FaultKind.TIMEOUT: (ErrorClass.TRANSIENT, AttemptOutcome.TIMEOUT),
    FaultKind.RATE_LIMITED: (ErrorClass.TRANSIENT, AttemptOutcome.RATE_LIMITED),
    FaultKind.SERVER_ERROR: (ErrorClass.TRANSIENT, AttemptOutcome.SERVER_ERROR),
    FaultKind.MALFORMED_JSON: (ErrorClass.PERMANENT, AttemptOutcome.MALFORMED),
    FaultKind.AUTH_ERROR: (ErrorClass.PERMANENT, AttemptOutcome.AUTH_ERROR),
    FaultKind.EMPTY_RESULT: (ErrorClass.QUALITY, AttemptOutcome.DATA_QUALITY),
    FaultKind.STALE_DATA: (ErrorClass.QUALITY, AttemptOutcome.DATA_QUALITY),
}


def always(kind: FaultKind, *, seed: int = 1) -> FaultConfig:
    """Return a profile that always injects exactly ``kind``."""
    return FaultConfig(
        name=f"always_{kind.value}",
        seed=seed,
        default=FaultRule(probability=1.0, kinds=(kind,)),
    )


def tracer() -> Tracer:
    """Return an in-memory tracer with deterministic span ids."""
    counter = iter(range(1, 10_000))
    return Tracer(
        trace_id="tr_faults",
        clock=FakeClock(),
        ids=IdFactory(uuid_factory=lambda: uuid.UUID(int=next(counter))),
    )


# --------------------------------------------------------------------------- off by default
async def test_the_default_profile_injects_nothing(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """A production-visible injector must be inert unless deliberately configured."""
    injector, runner = injected_registry()
    assert injector.active is False
    for _ in range(50):
        result = await injector.execute("financial_data_api", ARGS)
        assert result.status is ToolStatus.OK
    assert runner.count == 50
    assert injector.injected == ()


async def test_a_zero_probability_rule_injects_nothing(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """Keeping a documented rule in a profile while turning it off is a meaningful setting."""
    config = FaultConfig(name="paper", tools={"sec_filing_search": FaultRule(probability=0.0)})
    injector, runner = injected_registry(config)
    assert injector.active is False
    await injector.execute("sec_filing_search", ARGS)
    assert runner.count == 1


async def test_a_tool_with_no_rule_is_never_injected(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """Challenge 8 fails network tools only; a local tool must behave normally."""
    injector, runner = injected_registry(load_fault_config("challenge_8"))
    for _ in range(40):
        result = await injector.execute("calculation_engine", ARGS)
        assert result.status is ToolStatus.OK
    assert runner.count == 40


def test_an_active_profile_without_a_seed_is_rejected() -> None:
    """An unseeded injecting run cannot be reproduced, which is the point of the harness."""
    with pytest.raises(ValueError, match="sets no seed"):
        FaultConfig(name="unseeded", default=FaultRule(probability=0.5))


def test_an_inactive_profile_needs_no_seed() -> None:
    """The `off` profile is legitimate and carries no seed."""
    assert FaultConfig().active is False


def test_an_active_injector_warns_loudly(
    log_stream: io.StringIO,
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """A run injecting failures must not be mistaken for a run discovering them (PRD §73).

    Asserted against the real JSON log line rather than a substring of console output, because the
    warning has to be machine-readable: the profile and seed in it are what let a reader reproduce
    the run that produced a degraded report.
    """
    injected_registry(load_fault_config("challenge_8"))
    events = emitted(log_stream)
    warnings = [e for e in events if e["event"] == "fault_injection_active"]
    assert len(warnings) == 1
    assert warnings[0]["level"] == "warning"
    assert warnings[0]["profile"] == "challenge_8"
    assert warnings[0]["seed"] == 80000008


def test_an_inactive_injector_stays_quiet(
    log_stream: io.StringIO,
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """Otherwise every ordinary run would carry a warning nobody reads."""
    injected_registry()
    assert emitted(log_stream) == []


# --------------------------------------------------------------------------- the call is replaced
async def test_an_injected_fault_replaces_the_call_rather_than_following_it(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """A wrapper that called the provider and discarded the answer would spend quota per fault."""
    injector, runner = injected_registry(always(FaultKind.TIMEOUT))
    result = await injector.execute("financial_data_api", ARGS)
    assert result.status is ToolStatus.ERROR
    assert runner.count == 0, "the wrapped executor must never be reached"


async def test_a_non_injected_call_passes_its_arguments_through(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """The injector is a decorator: a delegated call must look exactly like a direct one."""
    injector, runner = injected_registry()
    await injector.execute("web_search", {"message": "nvidia"}, cache_class="web_search")
    assert runner.calls == [("web_search", {"message": "nvidia"})]


# --------------------------------------------------------------------------- fault kinds
@pytest.mark.parametrize("kind", list(FaultKind))
async def test_each_fault_kind_maps_to_the_right_error_class_and_outcome(
    kind: FaultKind,
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """The mapping is the contract: a rehearsal must produce the shape the real failure produces."""
    expected_class, expected_outcome = EXPECTED[kind]
    injector, _ = injected_registry(always(kind))
    result = await injector.execute("financial_data_api", ARGS)

    assert result.status is ToolStatus.ERROR
    assert len(result.attempts) == 1
    assert result.attempts[0].error_class == expected_class.value
    assert result.attempts[0].outcome is expected_outcome


def test_every_fault_kind_is_covered_by_the_expectation_table() -> None:
    """Guards against a new kind being added with no asserted classification."""
    assert set(EXPECTED) == set(FaultKind)


def test_the_seven_specified_kinds_exist() -> None:
    """PRD §73 names exactly these; a missing one is an unrehearsed recovery path."""
    assert {kind.value for kind in FaultKind} == {
        "timeout",
        "rate_limited",
        "server_error",
        "malformed_json",
        "auth_error",
        "empty_result",
        "stale_data",
    }


@pytest.mark.parametrize("kind", list(FaultKind))
async def test_no_fault_kind_ever_fabricates_data(
    kind: FaultKind,
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """CLAUDE.md §0.2: an injected *success* carrying invented figures is the forbidden case."""
    injector, _ = injected_registry(always(kind))
    result = await injector.execute("financial_data_api", ARGS)
    assert result.data == {}
    assert result.provenance == ()
    assert result.succeeded is False


async def test_a_rule_can_restrict_which_kinds_fire(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """Isolating one recovery route is how P33-P35 will be exercised individually."""
    config = FaultConfig(
        name="two_kinds",
        seed=7,
        default=FaultRule(probability=1.0, kinds=(FaultKind.TIMEOUT, FaultKind.RATE_LIMITED)),
    )
    injector, _ = injected_registry(config)
    for _ in range(40):
        await injector.execute("sec_filing_search", ARGS)
    kinds = {kind for _, kind in injector.injected}
    assert kinds <= {FaultKind.TIMEOUT, FaultKind.RATE_LIMITED}
    assert len(kinds) == 2, "a two-kind rule should reach both over forty draws"


def test_a_rule_must_allow_at_least_one_kind() -> None:
    """An empty kind list is an injector that can fire but has nothing to fire."""
    with pytest.raises(ValueError, match="at least one fault kind"):
        FaultRule(probability=0.5, kinds=())


def test_a_rule_may_not_repeat_a_kind() -> None:
    """A repeat silently doubles that kind's share of the distribution."""
    with pytest.raises(ValueError, match="repeats"):
        FaultRule(probability=0.5, kinds=(FaultKind.TIMEOUT, FaultKind.TIMEOUT))


# --------------------------------------------------------------------------- rate accuracy
@pytest.mark.parametrize("probability", [0.1, 0.5])
async def test_the_measured_rate_matches_the_configured_rate(
    probability: float,
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """A configured rate that the harness does not actually honour would invalidate Challenge 8.

    The band is four binomial standard deviations, so it scales with the trial count rather than
    being a tuned constant, and a correct implementation effectively never fails it.
    """
    trials = 4000
    config = FaultConfig(name="rate", seed=42, default=FaultRule(probability=probability))
    injector, runner = injected_registry(config)
    for _ in range(trials):
        await injector.execute("financial_data_api", ARGS)

    measured = len(injector.injected) / trials
    assert measured == pytest.approx(probability, abs=binomial_tolerance(probability, trials))
    assert runner.count == trials - len(injector.injected)


async def test_probability_one_fails_every_call(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """The boundary. An off-by-one in the comparison would let one call through."""
    injector, runner = injected_registry(always(FaultKind.SERVER_ERROR))
    for _ in range(25):
        await injector.execute("sec_filing_search", ARGS)
    assert len(injector.injected) == 25
    assert runner.count == 0


async def test_the_kind_distribution_is_roughly_uniform(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """All seven kinds must actually occur, or a profile silently rehearses a subset."""
    config = FaultConfig(name="all_kinds", seed=99, default=FaultRule(probability=1.0))
    injector, _ = injected_registry(config)
    for _ in range(700):
        await injector.execute("financial_data_api", ARGS)
    seen = {kind for _, kind in injector.injected}
    assert seen == set(FaultKind)


# ------------------------------------------------------------------- determinism (acceptance)
async def test_a_fixed_seed_produces_an_identical_fault_sequence() -> None:
    """P06 acceptance criterion: 50% injection with a fixed seed is reproducible.

    Two independently constructed injectors, same seed, same call sequence: the ``(tool, kind)`` log
    must match element for element, not merely in length or rate.
    """

    async def run() -> tuple[tuple[str, FaultKind], ...]:
        config = FaultConfig(name="half", seed=20261002, default=FaultRule(probability=0.5))
        injector = FaultInjector(CountingRunner(), config=config, clock=FakeClock())
        for index in range(200):
            await injector.execute("financial_data_api", {"message": f"q{index}"})
        return injector.injected

    first = await run()
    second = await run()
    assert first == second
    assert 0 < len(first) < 200, "a 50% rate should both fire and not fire over 200 calls"


async def test_a_different_seed_produces_a_different_sequence() -> None:
    """Otherwise the seed would not be doing anything and reproducibility would be accidental."""

    async def run(seed: int) -> tuple[tuple[str, FaultKind], ...]:
        config = FaultConfig(name="half", seed=seed, default=FaultRule(probability=0.5))
        injector = FaultInjector(CountingRunner(), config=config, clock=FakeClock())
        for index in range(200):
            await injector.execute("financial_data_api", {"message": f"q{index}"})
        return injector.injected

    assert await run(1) != await run(2)


async def test_the_sequence_is_unaffected_by_calls_to_ungoverned_tools() -> None:
    """The RNG is drawn only for governed tools, so unrelated traffic cannot shift the sequence."""

    async def run(*, interleave: bool) -> tuple[tuple[str, FaultKind], ...]:
        config = FaultConfig(
            name="one_tool",
            seed=5,
            tools={"financial_data_api": FaultRule(probability=0.5)},
        )
        injector = FaultInjector(CountingRunner(), config=config, clock=FakeClock())
        for index in range(100):
            await injector.execute("financial_data_api", {"message": f"q{index}"})
            if interleave:
                await injector.execute("web_search", {"message": "noise"})
        return injector.injected

    assert await run(interleave=False) == await run(interleave=True)


async def test_an_injected_rng_can_force_a_fault(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """Dependency injection down to the RNG, so a test need not sample to reach a branch."""
    config = FaultConfig(name="half", seed=1, default=FaultRule(probability=0.5))
    forced = random.Random(0)  # noqa: S311 - a fixed stream, so the branch is reached without sampling
    injector, runner = injected_registry(config, rng=forced)
    results = [await injector.execute("financial_data_api", ARGS) for _ in range(20)]
    assert any(r.status is ToolStatus.ERROR for r in results)
    assert runner.count + len(injector.injected) == 20


# ------------------------------------------------------------------- distinguishable (acceptance)
async def test_an_injected_fault_is_distinguishable_from_a_real_one_in_a_trace() -> None:
    """P06 acceptance criterion.

    A reader separates rehearsal from reality by *span kind*, not by matching a string in an error
    message: the injector emits ``injected_fault`` spans and the real executor emits ``tool_call``
    ones. The span also carries the kind, the profile and the seed, so the trace records enough to
    reproduce the run that produced it.
    """
    traced = tracer()
    injector = FaultInjector(
        CountingRunner(),
        config=always(FaultKind.RATE_LIMITED),
        tracer=traced,
        clock=FakeClock(),
    )
    await injector.execute("financial_data_api", ARGS)

    spans = [s for s in traced.spans if s.kind is SpanKind.INJECTED_FAULT]
    assert len(spans) == 1
    span = spans[0]
    assert span.name == "financial_data_api"
    assert span.component == "agent.fault_injection"
    assert span.status is SpanStatus.ERROR
    assert span.attrs["injected"] is True
    assert span.attrs["fault_kind"] == "rate_limited"
    assert span.attrs["profile"] == "always_rate_limited"
    assert span.attrs["seed"] == 1
    assert span.attrs["error_class"] == "transient"


async def test_no_injected_fault_span_is_emitted_for_a_delegated_call() -> None:
    """A clean call must leave no trace of the harness at all."""
    traced = tracer()
    injector = FaultInjector(CountingRunner(), tracer=traced, clock=FakeClock())
    await injector.execute("web_search", ARGS)
    assert traced.spans == ()


async def test_the_error_message_carries_the_injected_marker(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """The secondary discriminator, for a result that has travelled away from its span."""
    injector, _ = injected_registry(always(FaultKind.AUTH_ERROR))
    result = await injector.execute("sec_filing_search", ARGS)
    assert result.error is not None
    assert INJECTED_MARKER in result.error
    assert INJECTED_MARKER in (result.attempts[0].message or "")


async def test_every_injected_fault_is_logged(
    log_stream: io.StringIO,
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """The per-fault line is what distinguishes an injected failure in the *logs*, as the span does
    in the trace."""
    injector, _ = injected_registry(always(FaultKind.SERVER_ERROR))
    await injector.execute("financial_data_api", ARGS)
    faults = [e for e in emitted(log_stream) if e["event"] == "injected_fault"]
    assert len(faults) == 1
    assert faults[0]["tool"] == "financial_data_api"
    assert faults[0]["fault_kind"] == "server_error"


async def test_the_injected_log_records_the_tool_and_kind_in_order(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """The log is what the determinism test compares, so its ordering is part of the contract."""
    config = FaultConfig(
        name="both",
        seed=3,
        tools={
            "sec_filing_search": FaultRule(probability=1.0, kinds=(FaultKind.TIMEOUT,)),
            "financial_data_api": FaultRule(probability=1.0, kinds=(FaultKind.AUTH_ERROR,)),
        },
    )
    injector, _ = injected_registry(config)
    await injector.execute("sec_filing_search", ARGS)
    await injector.execute("financial_data_api", ARGS)
    assert injector.injected == (
        ("sec_filing_search", FaultKind.TIMEOUT),
        ("financial_data_api", FaultKind.AUTH_ERROR),
    )


async def test_an_injected_fault_is_attributed_to_the_right_tool(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """A fault attributed to the wrong tool would send the fallback chain down the wrong branch."""
    injector, _ = injected_registry(always(FaultKind.TIMEOUT))
    result = await injector.execute("peer_comparison", ARGS)
    assert result.tool == "peer_comparison"
    assert result.attempts[0].tool == "peer_comparison"


# --------------------------------------------------------------------------- profiles
def test_the_shipped_profiles_load() -> None:
    """A mistyped profile is caught here rather than in the middle of a challenge run."""
    assert load_fault_config("off").active is False
    assert load_fault_config("baseline").active is True
    assert load_fault_config("challenge_8").active is True


def test_the_baseline_profile_matches_the_audited_rate() -> None:
    """Ledger row B-17 (source B4.1): 10% of external API calls."""
    config = load_fault_config("baseline")
    assert config.default is not None
    assert config.default.probability == pytest.approx(0.10)


def test_the_challenge_8_profile_matches_the_audited_rates() -> None:
    """B-09: 50% on the two named tools; B-17: the 10% baseline on the other network tools."""
    config = load_fault_config("challenge_8")
    targets = {"financial_data_api", "sec_filing_search"}
    others = {"web_search", "news_sentiment", "earnings_transcript", "company_profile"}
    assert targets | others <= set(config.tools)
    for name in targets:
        assert config.tools[name].probability == pytest.approx(0.50)
    for name in set(config.tools) - targets:
        assert config.tools[name].probability == pytest.approx(0.10)
    assert config.default is None
    assert config.rule_for("calculation_engine") is None, "a local tool is never injected"


def test_every_shipped_profile_covers_all_seven_kinds_unless_deliberately_narrowed() -> None:
    """A profile that silently rehearsed one kind would overstate what it demonstrated."""
    for name in ("baseline", "challenge_8"):
        config = load_fault_config(name)
        rules = [*config.tools.values(), *([config.default] if config.default else [])]
        for rule in rules:
            assert set(rule.kinds) == set(FaultKind)


def test_an_unknown_profile_is_a_config_error() -> None:
    """Falling back to `off` would let a challenge report resilience it never demonstrated."""
    with pytest.raises(ConfigError, match="is not defined"):
        load_fault_config("nonesuch")


def test_a_missing_profile_file_is_a_config_error(tmp_path: Path) -> None:
    """The file travels with the repository; its absence is a broken checkout, not a default."""
    with pytest.raises(ConfigError, match="could not be read"):
        load_fault_config("off", path=tmp_path / "absent.yaml")


def test_an_invalid_profile_is_a_config_error(tmp_path: Path) -> None:
    """An active profile with no seed is rejected at load time, not at first injection."""
    path = tmp_path / "faults.yaml"
    path.write_text("profiles:\n  bad:\n    default:\n      probability: 0.5\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="is invalid"):
        load_fault_config("bad", path=path)


def test_a_file_without_a_profiles_mapping_is_a_config_error(tmp_path: Path) -> None:
    """A renamed top-level key must not read as an empty profile set."""
    path = tmp_path / "faults.yaml"
    path.write_text("rules: {}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="no 'profiles' mapping"):
        load_fault_config("off", path=path)


def test_the_profile_description_names_the_seed_and_the_rates() -> None:
    """It goes into the warning line, which is the only in-run record of what was configured."""
    described = load_fault_config("challenge_8").describe()
    assert "challenge_8" in described
    assert "seed=80000008" in described
    assert "financial_data_api=50%" in described


def test_an_unparsable_profile_file_is_a_config_error(tmp_path: Path) -> None:
    """A truncated edit to faults.yaml must stop a run, not silently inject nothing."""
    path = tmp_path / "faults.yaml"
    path.write_text("profiles:\n  bad: {unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_fault_config("bad", path=path)


async def test_the_profile_in_force_is_readable(
    injected_registry: Callable[..., tuple[FaultInjector, CountingRunner]],
) -> None:
    """A challenge report has to be able to state which profile produced it."""
    config = load_fault_config("challenge_8")
    injector, _ = injected_registry(config)
    assert injector.config is config
    assert injector.config.name == "challenge_8"
