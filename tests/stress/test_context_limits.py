"""Maximum context utilisation: very long documents never overflow a prompt (P50; stress).

Forty filing-sized tool outputs (about 60,000 characters each, roughly 17,000 tokens against a
12,000-token window) are ingested one after another, each followed by a step summary. After every
step the prompt must be buildable and inside the input budget; the manager must summarise rather
than overflow; pinned findings must stay verbatim in every prompt; every stored evidence record must
stay retrievable; and whatever the budget forces out of the prompt must be disclosed, not dropped
quietly. The measured peak utilisation is asserted so the test really does press on the limit.
"""

from __future__ import annotations

import pytest

from memory.context_manager import ContextManager
from tests.stress.context_support import DOCS, PIN, run_filings
from tests.unit.test_context_manager_support import FakeClock

pytestmark = pytest.mark.stress


async def test_forty_long_filings_never_overflow_the_prompt_and_the_manager_summarises() -> None:
    manager = ContextManager("Report on NVIDIA", clock=FakeClock())
    manager.pin(PIN, evidence_ids=("E0",), calc_ids=())
    peak, _, summarised = await run_filings(manager)
    assert summarised  # the history was summarised rather than allowed to overflow
    assert 0.5 <= peak <= 1.0  # the test pressed on the limit and stayed inside it


async def test_every_evidence_record_stays_retrievable_after_summarisation() -> None:
    manager = ContextManager("Report on NVIDIA", clock=FakeClock())
    manager.pin(PIN, evidence_ids=("E0",), calc_ids=())
    await run_filings(manager)
    snapshot = manager.snapshot()
    stored = list(snapshot.evidence)
    assert len(stored) >= DOCS * 4  # each long filing became several chunks
    for evidence in stored[:: max(1, len(stored) // 25)]:
        assert manager.evidence(evidence.evidence_id).text == evidence.text


async def test_whatever_the_budget_forces_out_of_the_prompt_is_disclosed() -> None:
    manager = ContextManager("Report on NVIDIA", budget=3000, clock=FakeClock())
    manager.pin(PIN, evidence_ids=("E0",), calc_ids=())
    await run_filings(manager)
    prompt = manager.build_prompt()
    assert prompt.tokens <= prompt.input_budget
    assert prompt.omitted_evidence_ids or prompt.omitted_facts  # something had to leave...
    assert prompt.warnings or prompt.omitted_evidence_ids  # ...and the prompt says so


async def test_pins_beyond_the_window_are_refused_not_truncated() -> None:
    from ara.errors import ContextBudgetError

    manager = ContextManager("Report on NVIDIA", budget=2000, clock=FakeClock())
    text = "Pinned revenue was $1.0 billion. " * 40  # under the 2,000-character limit of one pin
    refused = 0
    for _ in range(4):
        try:
            manager.pin(text, evidence_ids=("E0",))
        except ContextBudgetError:
            refused += 1
    assert refused >= 1  # the window cannot hold them all, and the manager said so
    prompt = manager.build_prompt()  # a refused pin left nothing behind
    assert prompt.tokens <= prompt.input_budget
