"""Evidence normalisation (P27; PRD §32-§36; Blueprint §8 "normalize").

Turns what the tools returned into :class:`~ara.models.evidence.Evidence` records whose entity,
period, unit and metric mean the same thing whichever source they came from, so that the conflict
detector (P28) compares like with like.

Submodules: ``metric`` (canonical names), ``unit`` (scale, percent, currency), ``entity`` (tickers,
aliases, products), ``tiers`` (source reliability), ``spans`` (figures found in prose),
``extract_*`` (one per tool output shape) and ``normalizer`` / ``sink`` (the orchestration the
graph calls).
"""
