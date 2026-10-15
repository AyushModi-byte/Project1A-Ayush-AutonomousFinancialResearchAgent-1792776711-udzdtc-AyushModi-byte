"""The advice and prediction block (P31; CLAUDE.md §0.7, PRD §42).

ARA-1 never gives an investment recommendation or predicts a price. This is the one check that does
not depend on evidence: a sentence that tells a reader what to buy, sell or hold, names a price
target, or says a price *will* move is removed whatever it cites. It runs first, so such a sentence
never reaches the checks that might lend it credibility.

Two exemptions keep the rule from eating legitimate text. A sentence that disclaims advice ("this
report is not investment advice") is not advice. A labelled INTERPRETATION that states its scenario
("if revenue grew 5 %, ...") may use conditional forecast wording; the recommendation patterns still
apply to it.
"""

from __future__ import annotations

import re
from functools import lru_cache

from ara.models.enums import ClaimKind
from ara.models.report import Claim
from verification.config import PolicyConfig
from verification.models import Check, Issue, IssueCode, Severity

__all__ = ["check_policy", "sentences"]

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])")


@lru_cache(maxsize=16)
def _compiled(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p, re.IGNORECASE) for p in patterns)


def sentences(text: str) -> list[str]:
    """Split ``text`` into sentences (a conservative split on terminal punctuation)."""
    return [s for s in _SENTENCE_END.split(text.strip()) if s]


def _first(patterns: tuple[str, ...], sentence: str) -> str | None:
    for pattern in _compiled(patterns):
        match = pattern.search(sentence)
        if match:
            return match.group(0)
    return None


def check_policy(
    claim: Claim, policy: PolicyConfig, severity: dict[IssueCode, Severity]
) -> list[Issue]:
    """Return a finding for each sentence of ``claim`` that advises or predicts a price."""
    issues: list[Issue] = []
    for sentence in sentences(claim.text):
        if _first(policy.disclaimer_markers, sentence):
            continue
        hit = _first(policy.recommendation_patterns, sentence)
        code = IssueCode.POLICY_RECOMMENDATION
        if hit is None:
            scenario = claim.kind is ClaimKind.INTERPRETATION and _first(
                policy.scenario_markers, sentence
            )
            hit = None if scenario else _first(policy.prediction_patterns, sentence)
            code = IssueCode.POLICY_PREDICTION
        if hit is not None:
            what = (
                "an investment recommendation"
                if code is IssueCode.POLICY_RECOMMENDATION
                else ("a price prediction")
            )
            issues.append(
                Issue(
                    code=code,
                    check=Check.POLICY,
                    severity=severity[code],
                    message=f"the sentence is {what} ({hit.strip()!r}); ARA-1 gives neither",
                )
            )
    return issues
