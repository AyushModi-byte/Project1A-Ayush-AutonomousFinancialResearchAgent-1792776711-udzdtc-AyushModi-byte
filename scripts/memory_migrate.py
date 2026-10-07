"""Re-embed the semantic-memory collection with a different embedding model.

Run this when ARA-1 refuses to open the collection with an ``EmbedderMismatchError``::

    python scripts/memory_migrate.py --path .chroma --embedder BAAI/bge-small-en-v1.5

Every record is re-embedded under the new model into a fresh collection; the old directory is kept
beside it as ``<path>.bak-<timestamp>`` and is never deleted. See ``memory/migrate.py``.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from ara.config import get_settings
from memory.embeddings import SentenceTransformerEmbedder
from memory.migrate import migrate_collection
from memory.policy import load_memory_policy


def main(argv: list[str] | None = None) -> int:
    """Run the migration; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--path", type=Path, default=None, help="Chroma directory (default: CHROMA_DIR)"
    )
    parser.add_argument("--embedder", required=True, help="new sentence-transformers model id")
    parser.add_argument("--collection", default=None, help="collection name (default: from config)")
    args = parser.parse_args(argv)
    settings = get_settings()
    path = args.path or settings.chroma_dir
    collection = args.collection or load_memory_policy().collection
    embedder = SentenceTransformerEmbedder(args.embedder)
    report = asyncio.run(migrate_collection(path, collection, embedder, tag=datetime.now(UTC)))
    print(
        f"migrated {report.records} records from {report.old_embedder} "
        f"({report.old_dimension} dims) to {report.new_embedder} ({report.new_dimension} dims); "
        f"old collection kept at {report.backup}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
