"""Tests for memory.embeddings: dimension discovery, lazy loading and result validation.

A stub loader stands in for sentence-transformers throughout, which keeps the suite offline (no
model download) and lets the failure paths be exercised deterministically.
"""

from typing import Any

import pytest

from memory.embeddings import (
    Embedder,
    EmbeddingError,
    SentenceTransformerEmbedder,
    SentenceTransformerLike,
)


class StubModel:
    """Minimal stand-in for ``SentenceTransformer``."""

    def __init__(
        self,
        *,
        dimension: int | None = 384,
        fail: bool = False,
        rows: list[list[object]] | None = None,
    ) -> None:
        self.dimension = dimension
        self.fail = fail
        self.rows = rows
        self.encode_calls: list[list[str]] = []
        self.encode_kwargs: list[dict[str, Any]] = []

    def get_sentence_embedding_dimension(self) -> int | None:
        return self.dimension

    def encode(self, sentences: list[str], /, **kwargs: Any) -> Any:
        self.encode_calls.append(list(sentences))
        self.encode_kwargs.append(dict(kwargs))
        if self.fail:
            raise RuntimeError("CUDA out of memory")
        if self.rows is not None:
            return self.rows
        size = self.dimension or 0
        return [[float(index)] * size for index, _ in enumerate(sentences)]


def loader_for(model: StubModel) -> Any:
    """Return a counting loader that always yields ``model``."""

    def load(name: str) -> SentenceTransformerLike:
        load.calls.append(name)  # type: ignore[attr-defined]
        return model

    load.calls = []  # type: ignore[attr-defined]
    return load


# --------------------------------------------------------------------------- construction
def test_construction_does_not_load_the_model() -> None:
    """Instantiating must not download anything, so offline tests stay offline."""
    load = loader_for(StubModel())
    embedder = SentenceTransformerEmbedder("stub/model", loader=load)
    assert load.calls == []
    assert embedder.is_loaded is False
    assert embedder.model_name == "stub/model"


def test_dimension_access_loads_the_model_exactly_once() -> None:
    load = loader_for(StubModel(dimension=768))
    embedder = SentenceTransformerEmbedder("stub/model", loader=load)
    assert embedder.dimension == 768
    assert embedder.dimension == 768
    assert load.calls == ["stub/model"]


def test_dimension_comes_from_the_model_not_a_constant() -> None:
    """PRD §29 / ADR-004: the dimension is discovered, never hardcoded."""
    for reported in (384, 768, 1024):
        embedder = SentenceTransformerEmbedder(
            "stub/model", loader=loader_for(StubModel(dimension=reported))
        )
        assert embedder.dimension == reported


def test_empty_model_name_is_rejected() -> None:
    with pytest.raises(EmbeddingError, match="model name is required"):
        SentenceTransformerEmbedder("   ")


def test_non_positive_batch_size_is_rejected() -> None:
    with pytest.raises(EmbeddingError, match="batch_size must be positive"):
        SentenceTransformerEmbedder("stub/model", batch_size=0)


@pytest.mark.parametrize("reported", [None, 0, -1])
def test_model_without_a_dimension_is_an_error(reported: int | None) -> None:
    """Better to fail loudly than to create a vector store with a guessed size."""
    embedder = SentenceTransformerEmbedder(
        "stub/model", loader=loader_for(StubModel(dimension=reported))
    )
    with pytest.raises(EmbeddingError, match="never assumes one"):
        _ = embedder.dimension


def test_model_load_failure_is_wrapped() -> None:
    def failing_loader(name: str) -> SentenceTransformerLike:
        raise OSError("no such model")

    embedder = SentenceTransformerEmbedder("stub/model", loader=failing_loader)
    with pytest.raises(OSError, match="no such model"):
        _ = embedder.dimension


# --------------------------------------------------------------------------- embedding
async def test_embed_documents_returns_one_vector_per_text() -> None:
    model = StubModel(dimension=4)
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model))
    vectors = await embedder.embed_documents(["alpha", "beta", "gamma"])
    assert len(vectors) == 3
    assert all(len(vector) == 4 for vector in vectors)
    assert model.encode_calls == [["alpha", "beta", "gamma"]]


async def test_embed_query_returns_a_single_vector() -> None:
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(StubModel(dimension=4)))
    vector = await embedder.embed_query("what was revenue")
    assert len(vector) == 4


async def test_empty_input_returns_no_vectors_and_never_loads() -> None:
    load = loader_for(StubModel())
    embedder = SentenceTransformerEmbedder("stub/model", loader=load)
    assert await embedder.embed_documents([]) == []
    assert load.calls == []


async def test_batching_splits_large_inputs() -> None:
    model = StubModel(dimension=2)
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model), batch_size=2)
    vectors = await embedder.embed_documents(["a", "b", "c", "d", "e"])
    assert len(vectors) == 5
    assert [len(call) for call in model.encode_calls] == [2, 2, 1]


async def test_normalization_is_requested_by_default() -> None:
    model = StubModel(dimension=2)
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model))
    await embedder.embed_documents(["a"])
    assert model.encode_kwargs[0]["normalize_embeddings"] is True
    assert model.encode_kwargs[0]["show_progress_bar"] is False


async def test_normalization_can_be_disabled() -> None:
    model = StubModel(dimension=2)
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model), normalize=False)
    await embedder.embed_documents(["a"])
    assert model.encode_kwargs[0]["normalize_embeddings"] is False


@pytest.mark.parametrize("text", ["", "   ", "\n\t"])
async def test_blank_text_is_rejected(text: str) -> None:
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(StubModel(dimension=2)))
    with pytest.raises(EmbeddingError, match="empty or whitespace-only"):
        await embedder.embed_documents(["fine", text])


async def test_encode_failure_is_wrapped_with_batch_size() -> None:
    embedder = SentenceTransformerEmbedder(
        "stub/model", loader=loader_for(StubModel(dimension=2, fail=True))
    )
    with pytest.raises(EmbeddingError) as excinfo:
        await embedder.embed_documents(["a", "b"])
    assert "batch of 2" in str(excinfo.value)
    assert excinfo.value.transient is False


async def test_wrong_dimension_from_the_model_is_detected() -> None:
    """Guards against a silent dimension mismatch reaching the vector store."""
    model = StubModel(dimension=4, rows=[[1.0, 2.0]])
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model))
    with pytest.raises(EmbeddingError, match="2-dimensional vector where 4"):
        await embedder.embed_documents(["a"])


async def test_non_numeric_vector_is_detected() -> None:
    model = StubModel(dimension=2, rows=[["x", "y"]])
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model))
    with pytest.raises(EmbeddingError, match="non-numeric vector"):
        await embedder.embed_documents(["a"])


async def test_non_iterable_encode_result_is_detected() -> None:
    class BadModel(StubModel):
        def encode(self, sentences: list[str], /, **kwargs: Any) -> Any:
            return 42

    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(BadModel(dimension=2)))
    with pytest.raises(EmbeddingError, match="not iterable"):
        await embedder.embed_documents(["a"])


async def test_integer_vectors_are_coerced_to_floats() -> None:
    model = StubModel(dimension=3, rows=[[1, 2, 3]])
    embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(model))
    vectors = await embedder.embed_documents(["a"])
    assert vectors == [[1.0, 2.0, 3.0]]
    assert all(isinstance(value, float) for value in vectors[0])


# --------------------------------------------------------------------------- protocol
def test_adapter_satisfies_the_embedder_protocol() -> None:
    embedder: Embedder = SentenceTransformerEmbedder("stub/model", loader=loader_for(StubModel()))
    assert isinstance(embedder, Embedder)


def test_stub_satisfies_the_sentence_transformer_protocol() -> None:
    """Keeps the test double honest about the slice of the library we depend on."""
    assert isinstance(StubModel(), SentenceTransformerLike)


# --------------------------------------------------------------------------- prefixes (P15)
async def test_query_and_document_prefixes_are_applied_to_the_right_side() -> None:
    model = StubModel(dimension=4)
    embedder = SentenceTransformerEmbedder(
        "m", loader=loader_for(model), query_prefix="query: ", doc_prefix="passage: "
    )
    await embedder.embed_documents(["alpha", "beta"])
    await embedder.embed_query("what is alpha")
    assert model.encode_calls == [["passage: alpha", "passage: beta"], ["query: what is alpha"]]


async def test_a_model_without_prefixes_sees_the_text_unchanged() -> None:
    model = StubModel(dimension=4)
    embedder = SentenceTransformerEmbedder("m", loader=loader_for(model))
    await embedder.embed_query("q")
    await embedder.embed_documents(["d"])
    assert model.encode_calls == [["q"], ["d"]]
    assert await embedder.embed_documents([]) == []


def test_the_policy_supplies_the_prefixes_for_the_default_model() -> None:
    from ara.config import Settings
    from memory.policy import load_memory_policy
    from memory.semantic import build_embedder

    policy = load_memory_policy()
    default = Settings().embedding_model
    assert default == "intfloat/e5-small-v2"
    assert policy.prefixes_for(default) == ("query: ", "passage: ")
    assert policy.prefixes_for("other/model") == ("", "")
    embedder = build_embedder(default, policy, loader=loader_for(StubModel(dimension=4)))
    assert embedder.model_name == default
