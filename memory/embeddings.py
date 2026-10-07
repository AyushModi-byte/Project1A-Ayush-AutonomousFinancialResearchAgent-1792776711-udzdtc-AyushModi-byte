"""Embedding interface and local sentence-transformers adapter (PRD §29, ADR-004).

Two rules this module exists to enforce:

* **The dimension is read from the model, never hardcoded.** PRD §29 and ADR-004 require it, and
  it is what lets P15 swap ``all-MiniLM-L6-v2`` for ``e5-small-v2`` or a larger
  model without a migration bug: the Chroma collection records the dimension it was built with.
* **The model is loaded lazily, through an injected loader.** Constructing the adapter must not
  download anything, so the offline test suite can exercise the contract with a stub loader while
  ``pytest-socket`` still blocks the network.

Embedding runs on the CPU and blocks, so calls are dispatched to a worker thread; the async
interface keeps the graph's I/O concurrency intact.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any, Protocol, cast, runtime_checkable

from ara.errors import AraError

__all__ = [
    "Embedder",
    "EmbeddingError",
    "SentenceTransformerEmbedder",
    "SentenceTransformerLike",
]


class EmbeddingError(AraError):
    """Embedding failed: the model could not be loaded, or produced an unusable result."""

    transient = False


@runtime_checkable
class Embedder(Protocol):
    """Provider-agnostic embedding interface.

    Implementations must be consistent: ``embed_query`` and ``embed_documents`` produce vectors in
    the same space, of length :attr:`dimension`.
    """

    @property
    def model_name(self) -> str:
        """Return the identifier of the underlying model, stored in collection metadata."""
        ...

    @property
    def dimension(self) -> int:
        """Return the embedding dimension, discovered from the model."""
        ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed documents for storage.

        Raises:
            EmbeddingError: If the model cannot be loaded or returns a malformed result.
        """
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string.

        Raises:
            EmbeddingError: If the model cannot be loaded or returns a malformed result.
        """
        ...


@runtime_checkable
class SentenceTransformerLike(Protocol):
    """The slice of ``sentence_transformers.SentenceTransformer`` this adapter uses.

    Declaring it as a protocol means tests inject a stub without importing torch, and the adapter
    does not depend on the concrete class.
    """

    def get_sentence_embedding_dimension(self) -> int | None:
        """Return the output dimension of the pooling layer."""
        ...

    def encode(self, sentences: list[str], /, **kwargs: Any) -> Any:
        """Encode sentences into vectors.

        The parameter is positional-only and the types are deliberately loose: the real method is
        a large overload set returning numpy arrays or torch tensors depending on its keywords,
        and :func:`_coerce_vectors` is what pins the result down to ``list[list[float]]``.
        """
        ...


def _default_loader(model_name: str) -> SentenceTransformerLike:
    """Load a real sentence-transformers model.

    Imported inside the function so that importing this module costs nothing: the first call pays
    for torch, and an offline test that injects a loader never pays at all.

    Raises:
        EmbeddingError: If sentence-transformers is unavailable or the model cannot be loaded
            (for instance, no network on first use and nothing in the local cache).
    """
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:  # pragma: no cover - dependency is declared in pyproject
        raise EmbeddingError(
            'sentence-transformers is not installed. Run `pip install -e ".[dev]"`.',
        ) from exc
    try:
        # SentenceTransformer.encode is a large overload set, which mypy cannot match against a
        # single protocol method even though the runtime shape is exactly what we need. The cast
        # records that: the protocol is the contract, and _coerce_vectors validates the result.
        return cast(SentenceTransformerLike, SentenceTransformer(model_name))
    except Exception as exc:  # the library raises OSError, ValueError, HTTP errors and more
        raise EmbeddingError(
            f"Could not load embedding model {model_name!r}: {type(exc).__name__}. "
            "The first load downloads the model, so it needs network access once.",
            context={"model": model_name},
        ) from exc


class SentenceTransformerEmbedder:
    """Local, free, quota-free embedder backed by sentence-transformers.

    Args:
        model_name: Hugging Face model id, e.g. ``intfloat/e5-small-v2``. The default was chosen by
            the P15 benchmark (ADR-004).
        query_prefix: Text the model's authors require before a query (E5: ``query: ``).
        doc_prefix: Text they require before a passage (E5: ``passage: ``). Both are empty for
            models that need none; ``config/memory.yaml`` lists the ones that do.
        loader: Injected factory returning a loaded model. Defaults to the real loader.
        batch_size: Documents per ``encode`` call.
        normalize: Return unit-length vectors, so cosine similarity equals the dot product.
    """

    def __init__(
        self,
        model_name: str,
        *,
        loader: Callable[[str], SentenceTransformerLike] | None = None,
        batch_size: int = 32,
        normalize: bool = True,
        query_prefix: str = "",
        doc_prefix: str = "",
    ) -> None:
        if not model_name.strip():
            raise EmbeddingError("An embedding model name is required.")
        if batch_size < 1:
            raise EmbeddingError(f"batch_size must be positive, got {batch_size}.")
        self._model_name = model_name
        self._loader = loader or _default_loader
        self._batch_size = batch_size
        self._normalize = normalize
        self._query_prefix = query_prefix
        self._doc_prefix = doc_prefix
        self._model: SentenceTransformerLike | None = None
        self._dimension: int | None = None

    @property
    def model_name(self) -> str:
        """Return the model identifier."""
        return self._model_name

    @property
    def dimension(self) -> int:
        """Return the embedding dimension, loading the model on first access.

        Raises:
            EmbeddingError: If the model does not report a dimension, which would otherwise lead
                to a vector store created with a guessed size.
        """
        if self._dimension is None:
            model = self._load()
            # sentence-transformers renamed the method; prefer the new name, keep the old for
            # older releases and for the protocol stubs the tests inject.
            getter = getattr(model, "get_embedding_dimension", None)
            reported = getter() if callable(getter) else model.get_sentence_embedding_dimension()
            if reported is None or reported <= 0:
                raise EmbeddingError(
                    f"Model {self._model_name!r} reported no embedding dimension "
                    f"({reported!r}); ARA-1 never assumes one (PRD §29).",
                    context={"model": self._model_name},
                )
            self._dimension = int(reported)
        return self._dimension

    @property
    def is_loaded(self) -> bool:
        """Return True once the underlying model has been instantiated."""
        return self._model is not None

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed ``texts`` in batches, off the event loop.

        Raises:
            EmbeddingError: If a text is empty, or the model returns a malformed result.
        """
        return await self._embed(texts, self._doc_prefix)

    async def embed_query(self, text: str) -> list[float]:
        """Embed one query string.

        Raises:
            EmbeddingError: If ``text`` is empty, or the model returns a malformed result.
        """
        vectors = await self._embed([text], self._query_prefix)
        return vectors[0]

    async def _embed(self, texts: Sequence[str], prefix: str) -> list[list[float]]:
        if not texts:
            return []
        if any(not text.strip() for text in texts):
            raise EmbeddingError("Refusing to embed an empty or whitespace-only text.")
        return await asyncio.to_thread(self._encode, [prefix + text for text in texts])

    # ------------------------------------------------------------------ internals
    def _load(self) -> SentenceTransformerLike:
        """Return the loaded model, instantiating it on first use."""
        if self._model is None:
            self._model = self._loader(self._model_name)
        return self._model

    def _encode(self, texts: list[str]) -> list[list[float]]:
        """Run the blocking encode call and coerce the result to plain lists of floats."""
        model = self._load()
        expected = self.dimension
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            try:
                raw = model.encode(
                    batch,
                    batch_size=self._batch_size,
                    normalize_embeddings=self._normalize,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                )
            except Exception as exc:  # the library raises a variety of exception types
                raise EmbeddingError(
                    f"Embedding failed for a batch of {len(batch)} text(s): {type(exc).__name__}.",
                    context={"model": self._model_name},
                ) from exc
            vectors.extend(_coerce_vectors(raw, expected=expected, model_name=self._model_name))
        return vectors


def _coerce_vectors(raw: object, *, expected: int, model_name: str) -> list[list[float]]:
    """Convert an encode result into ``list[list[float]]`` and check its shape.

    Accepts anything sequence-like, including a numpy array, without importing numpy.

    Raises:
        EmbeddingError: If the result is not a sequence of equal-length numeric vectors.
    """
    try:
        rows = list(raw)  # type: ignore[call-overload]
    except TypeError as exc:
        raise EmbeddingError(
            f"Model {model_name!r} returned {type(raw).__name__}, which is not iterable.",
            context={"model": model_name},
        ) from exc
    vectors: list[list[float]] = []
    for index, row in enumerate(rows):
        try:
            vector = [float(value) for value in row]
        except (TypeError, ValueError) as exc:
            raise EmbeddingError(
                f"Model {model_name!r} returned a non-numeric vector at position {index}.",
                context={"model": model_name},
            ) from exc
        if len(vector) != expected:
            raise EmbeddingError(
                f"Model {model_name!r} returned a {len(vector)}-dimensional vector where "
                f"{expected} was expected.",
                context={"model": model_name, "expected": expected, "actual": len(vector)},
            )
        vectors.append(vector)
    return vectors
