"""A question put to the entailment model once is not put again in the same run (P51)."""

from __future__ import annotations

import pytest

from ara.errors import LLMUnavailableError
from graph.wiring_verify import RouterEntailer
from tests.unit.test_verification_pipeline import WRONG, text_claim
from tests.unit.verify_support import ScriptedEntailer, claim, make_pipeline, verify
from verification.ports import Stance

SUPPORTS = Stance(stance="supports", quote="Competition in cloud services")


async def test_the_same_question_is_asked_of_the_model_once() -> None:
    inner = ScriptedEntailer(SUPPORTS)
    cache = RouterEntailer(object(), inner=inner)
    first = await cache.judge("claim", "passage")
    again = await cache.judge("claim", "passage")
    assert first == again == SUPPORTS
    assert (inner.calls, cache.asked, cache.reused) == (1, 1, 1)


async def test_a_different_claim_or_passage_is_a_new_question() -> None:
    inner = ScriptedEntailer(SUPPORTS)
    cache = RouterEntailer(object(), inner=inner)
    for claim_text, passage in (("a", "p"), ("b", "p"), ("a", "q")):
        await cache.judge(claim_text, passage)
    assert inner.calls == 3
    assert cache.reused == 0


async def test_an_unavailable_model_is_not_remembered() -> None:
    inner = ScriptedEntailer(SUPPORTS, unavailable=True)
    cache = RouterEntailer(object(), inner=inner)
    with pytest.raises(LLMUnavailableError):
        await cache.judge("claim", "passage")
    inner.unavailable = False
    assert await cache.judge("claim", "passage") == SUPPORTS
    assert inner.calls == 2
    assert cache.reused == 0


async def test_a_second_verification_pass_does_not_re_ask_about_an_unchanged_claim() -> None:
    claims = [text_claim(), claim("C2", WRONG)]
    plain = ScriptedEntailer(SUPPORTS)
    before = await verify(claims, pipeline=make_pipeline(entailer=plain))
    inner = ScriptedEntailer(SUPPORTS)
    cache = RouterEntailer(object(), inner=inner)
    after = await verify(claims, pipeline=make_pipeline(entailer=cache))
    assert before.passes == after.passes >= 2
    assert plain.calls == before.passes  # one question per pass, repeated
    assert inner.calls == 1
    assert cache.reused == after.passes - 1


async def test_the_verdicts_are_the_same_with_and_without_the_cache() -> None:
    claims = [text_claim(), claim("C2", WRONG)]
    before = await verify(claims, pipeline=make_pipeline(entailer=ScriptedEntailer(SUPPORTS)))
    after = await verify(
        claims,
        pipeline=make_pipeline(entailer=RouterEntailer(object(), inner=ScriptedEntailer(SUPPORTS))),
    )
    for claim_id in ("C1", "C2"):
        assert before.verdict(claim_id) == after.verdict(claim_id)
        assert before.codes(claim_id) == after.codes(claim_id)
        assert before.text(claim_id) == after.text(claim_id)
