"""Building the run's evidence collector (P27): the composition of the normalisation layer.

One place decides which concrete pieces the normaliser uses in a run: the SEC company table (already
fetched for the query analyzer, so no extra request), the three configuration files, the run's
evidence-id counter, and - when a model is available - the figure proposer. The memory hook is the
long-term memory's ``write_incremental``: unverified, entity-tagged, tier-capped (P19).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from agent.narrative_llm import LlmThesisWriter
from agent.query_analyzer import StructuredLLM
from agent.span_llm import LlmFigureProposer
from agent.stance_llm import LlmStanceClassifier
from ara.ids import IdFactory
from ara.origins import load_origin_map
from memory.service import LongTermMemory
from synthesis.composer import SynthesisComposer
from synthesis.confidence import ConfidenceModel
from synthesis.conflict_compare import Comparator
from synthesis.conflict_config import load_conflict_config
from synthesis.conflict_resolver import ConflictResolver
from synthesis.derived import CalculationProvider
from synthesis.engine import ConflictEngine
from synthesis.normalize.config import load_normalization_config
from synthesis.normalize.entity import Registrant, load_entity_dictionary
from synthesis.normalize.metric import load_metric_registry
from synthesis.normalize.normalizer import EvidenceNormalizer
from synthesis.normalize.sink import EvidenceCollector
from synthesis.normalize.tiers import load_tier_table
from synthesis.resolution_config import load_resolution_config
from synthesis.settlement import Settler
from synthesis.synth_config import load_synthesis_config
from synthesis.triangulation import Triangulator
from tools.sec_index import CompanyRef

__all__ = ["build_collector", "build_composer", "build_conflict_engine", "build_settler"]


def build_collector(
    tickers: Mapping[str, CompanyRef],
    *,
    config_dir: Path,
    ids: IdFactory,
    memory: LongTermMemory | None,
    llm: StructuredLLM | None,
) -> EvidenceCollector:
    """Assemble the normaliser and the collector the executor hands each tool call to.

    Args:
        tickers: SEC's ticker table (ticker to company), the authority on who a ticker is.
        config_dir: Holds ``metrics_registry.yaml``, ``entity_dictionary.yaml``,
            ``normalization.yaml`` and ``source_tiers.yaml``.
        ids: The run's id factory, so evidence ids continue the run's ``E<n>`` sequence.
        memory: Long-term memory, written to as evidence is normalised; ``None`` disables the hook.
        llm: A model for reading figures out of call text; ``None`` uses the rules alone.
    """
    registrants = [Registrant(ticker, ref.cik, ref.name) for ticker, ref in tickers.items()]
    normalizer = EvidenceNormalizer(
        entities=load_entity_dictionary(registrants, config_dir),
        metrics=load_metric_registry(config_dir),
        tiers=load_tier_table(config_dir),
        config=load_normalization_config(config_dir),
        next_id=ids.next_evidence_id,
        proposer=None if llm is None else LlmFigureProposer(llm),
    )
    return EvidenceCollector(
        normalizer, memory_writer=None if memory is None else memory.write_incremental
    )


def build_conflict_engine(config_dir: Path, *, llm: StructuredLLM | None) -> ConflictEngine:
    """Assemble the conflict-detection engine (P28).

    Args:
        config_dir: Holds ``conflict.yaml``.
        llm: A model for reading stances out of text sources; ``None`` leaves the text path off and
            the detection result says so.
    """
    return ConflictEngine(
        load_conflict_config(config_dir),
        classifier=None if llm is None else LlmStanceClassifier(llm),
    )


def build_settler(config_dir: Path) -> Settler:
    """Assemble conflict resolution, triangulation and confidence scoring (P29).

    Args:
        config_dir: Holds ``conflict.yaml``, ``resolution.yaml``, ``source_tiers.yaml`` and
            ``source_origins.yaml``.
    """
    quantitative = load_conflict_config(config_dir).quantitative
    config = load_resolution_config(config_dir)
    origins = load_origin_map(config_dir / "source_origins.yaml")
    comparator = Comparator(quantitative)
    confidence = ConfidenceModel(config.confidence, load_tier_table(config_dir), origins)
    return Settler(
        resolver=ConflictResolver(
            quantitative=quantitative,
            config=config,
            comparator=comparator,
            confidence=confidence,
            origins=origins,
        ),
        triangulator=Triangulator(
            quantitative=quantitative,
            triangulation=config.triangulation,
            confidence=config.confidence,
            comparator=comparator,
            origins=origins,
        ),
        confidence=confidence,
        comparator=comparator,
        origins=origins,
    )


def build_composer(
    config_dir: Path, *, llm: StructuredLLM | None, calculator: CalculationProvider | None
) -> SynthesisComposer:
    """Assemble the synthesis composer (P30).

    Args:
        config_dir: Holds ``synthesis.yaml``, ``conflict.yaml``, ``resolution.yaml``,
            ``source_tiers.yaml`` and ``source_origins.yaml``.
        llm: A model for scoring management tone and proposing a summary sentence per thread;
            ``None`` leaves both off (the bundle says so).
        calculator: Runs growth and margin calculations (tool T12); ``None`` derives nothing.
    """
    resolution = load_resolution_config(config_dir)
    origins = load_origin_map(config_dir / "source_origins.yaml")
    return SynthesisComposer(
        config=load_synthesis_config(config_dir),
        stance_config=load_conflict_config(config_dir).stance,
        confidence=ConfidenceModel(resolution.confidence, load_tier_table(config_dir), origins),
        calculator=calculator,
        classifier=None if llm is None else LlmStanceClassifier(llm),
        writer=None if llm is None else LlmThesisWriter(llm),
    )
