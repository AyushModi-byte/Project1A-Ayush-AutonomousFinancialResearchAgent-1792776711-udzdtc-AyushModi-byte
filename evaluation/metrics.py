"""The automated metric engines, registered (P39; PRD §64).

:func:`automated_engines` returns the engine for each metric that has an automated part: FA-1..FA-5,
CO-1..CO-4, AD-2, AD-3, AD-4, CS-2, CS-4, AB-1, AB-2, AB-4, AB-5. The judge metrics (AD-1, CS-1,
CS-3, AB-3) have none until P40, and the judged part of an auto+judge metric is P40's. Every
engine returns a :class:`~ara.models.runtime.MetricResult` whose ``inputs_ref`` says which records
it used; a metric that cannot be computed returns ``None`` with its reason, never a silent 0 or 1.

Two parts need something injected: FA-1's independent re-fetch (a live source; ``Refetcher``) and
CO-4's embedding matcher (``RiskMatcher``). Without them the sample is not taken and the lexical
matcher is used, and the result says so.
"""

from __future__ import annotations

from ara.models.enums import MetricID
from evaluation.metric_config import MetricConfig, load_metric_config
from evaluation.metrics_ab import ab_1, ab_2, ab_4, ab_5
from evaluation.metrics_ad_cs import ad_2, ad_3, ad_4, cs_2, cs_4
from evaluation.metrics_co import LexicalMatcher, RiskMatcher, co_1, co_2, co_3, co_4
from evaluation.metrics_common import Engine
from evaluation.metrics_fa import Refetcher, fa_1, fa_2, fa_3, fa_4, fa_5

__all__ = [
    "LexicalMatcher",
    "Refetcher",
    "RiskMatcher",
    "automated_engines",
]


def automated_engines(
    config: MetricConfig | None = None,
    *,
    refetcher: Refetcher | None = None,
    matcher: RiskMatcher | None = None,
) -> dict[MetricID, Engine]:
    """Return the automated engine of every metric that has one."""
    cfg = config or load_metric_config()
    return {
        MetricID.FA_1: fa_1(cfg, refetcher),
        MetricID.FA_2: fa_2(cfg),
        MetricID.FA_3: fa_3(cfg),
        MetricID.FA_4: fa_4(cfg),
        MetricID.FA_5: fa_5(cfg),
        MetricID.CO_1: co_1(cfg),
        MetricID.CO_2: co_2(cfg),
        MetricID.CO_3: co_3(cfg),
        MetricID.CO_4: co_4(cfg, matcher),
        MetricID.AD_2: ad_2(cfg),
        MetricID.AD_3: ad_3(cfg),
        MetricID.AD_4: ad_4(cfg),
        MetricID.CS_2: cs_2(cfg),
        MetricID.CS_4: cs_4(cfg),
        MetricID.AB_1: ab_1(cfg),
        MetricID.AB_2: ab_2(cfg),
        MetricID.AB_4: ab_4(cfg),
        MetricID.AB_5: ab_5(cfg),
    }
