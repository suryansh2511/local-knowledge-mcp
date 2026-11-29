"""Persistent ChromaDB access with Ollama-provided embeddings."""

from __future__ import annotations

from pathlib import Path

import chromadb
from chromadb.api.models.Collection import Collection

from src.config import CHROMA_COLLECTION, CHROMA_DIR

_collections: dict[tuple[Path, str], Collection] = {}


def get_collection(
    path: Path = CHROMA_DIR,
    collection_name: str = CHROMA_COLLECTION,
) -> Collection:
    absolute_path = path.expanduser().resolve()
    key = (absolute_path, collection_name)
    if key not in _collections:
        absolute_path.mkdir(parents=True, exist_ok=True)
        client = chromadb.PersistentClient(path=str(absolute_path))
        _collections[key] = client.get_or_create_collection(
            name=collection_name,
            embedding_function=None,
            metadata={"hnsw:space": "cosine"},
        )
    return _collections[key]
