"""The one part of the cassette engine that cannot be tested offline: recording over the network.

Everything else about recording — scrubbing, the file format, matching, the save-only-on-success
rule — is covered by :mod:`tests.unit.test_cassettes` without a socket. What remains is the leg
where respx passes a request through to a real provider and hands back what came back, and that
cannot be proven without making the request.

So this module is marked ``live``: skipped unless ``ARA_LIVE=1``, like every other test that spends
quota. It records against SEC EDGAR rather than a keyed provider, because EDGAR needs no key and
exercises the case that actually matters for recording hygiene — a mandated ``User-Agent`` header
that must survive into the cassette while any credential does not.

Recorded to a temporary directory, never into ``tests/fixtures``: a test that rewrote a committed
fixture would make the suite's behaviour depend on who last ran it with ``ARA_LIVE=1``.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from ara.config import Settings
from ara.http import build_async_client
from tests.cassettes import Cassette, CassetteMode, play

pytestmark = pytest.mark.live

#: A small, stable, key-free EDGAR endpoint: Microsoft's submissions index.
EDGAR_URL = "https://data.sec.gov/submissions/CIK0000789019.json"


@pytest.fixture
def temp_fixtures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the cassette layout at a temporary directory."""
    monkeypatch.setattr("tests.cassettes.cassette.fixtures_root", lambda: tmp_path)
    return tmp_path


async def test_recording_captures_a_real_response_and_it_replays(temp_fixtures: Path) -> None:
    """Record live, then replay the file, and assert the two agree.

    This is the end-to-end proof that the recorder's output is something the replayer can consume:
    the two halves share a file format and a match key, and a mismatch between them would otherwise
    only surface the first time someone tried to use a freshly recorded fixture.
    """
    settings = Settings(sec_contact_email="ara1-test@example.com")

    with play("sec_filing_search", "live_submissions", mode=CassetteMode.RECORD) as recorder:
        async with build_async_client(
            settings=settings, user_agent=settings.sec_user_agent(), timeout_s=45.0
        ) as client:
            live = await client.get(EDGAR_URL)

    assert live.status_code == 200
    assert live.json()["cik"] == "0000789019"
    assert len(recorder.interactions) == 1

    replayed = Cassette("sec_filing_search", "live_submissions", mode=CassetteMode.REPLAY)
    response = replayed.match(httpx.Request("GET", EDGAR_URL))
    assert response.status_code == 200
    assert response.json()["cik"] == "0000789019"


async def test_a_recorded_cassette_keeps_the_mandated_user_agent_and_no_credential(
    temp_fixtures: Path,
) -> None:
    """Scrubbing must remove credentials without removing the evidence of compliant access.

    SEC's access policy mandates a descriptive ``User-Agent`` and serves 403 without one
    (docs/API_VIABILITY.md §2). Recording it is how a reviewer can see the call was made properly —
    so the scrubber has to be precise rather than aggressive.
    """
    settings = Settings(sec_contact_email="ara1-test@example.com")

    with play("sec_filing_search", "live_ua", mode=CassetteMode.RECORD) as recorder:
        async with build_async_client(
            settings=settings, user_agent=settings.sec_user_agent(), timeout_s=45.0
        ) as client:
            await client.get(EDGAR_URL)

    path = recorder.save()
    text = path.read_text(encoding="utf-8")
    assert "ara1-test@example.com" in text, "the mandated User-Agent must survive scrubbing"
    assert "authorization" not in text.lower() or '"authorization": "***"' in text.lower()
