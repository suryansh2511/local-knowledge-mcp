"""Retrieve the most relevant document chunks from persistent ChromaDB."""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from chromadb.api.models.Collection import Collection

from src.config import DEFAULT_TOP_K, DOCS_DIR, MAX_TOP_K
from src.ingest import remove_missing_source_chunks
from src.observability import log_stage, new_request_id
from src.ollama_service import embed_texts
from src.vector_store import get_collection

Embedder = Callable[[Sequence[str], str | None], list[list[float]]]
logger = logging.getLogger("local_rag")


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    id: str
    text: str
    filename: str
    page: int
    chunk_id: int
    distance: float
    location: str | None = None

    @property
    def score(self) -> float:
        return 1.0 - self.distance

    def source(self) -> dict[str, str | int | None]:
        return {
            "filename": self.filename,
            "page": self.page if self.page > 0 else None,
            "location": self.location,
        }

    def as_dict(self) -> dict[str, str | int | float | None]:
        return {
            "id": self.id,
            "text": self.text,
            "filename": self.filename,
            "page": self.page if self.page > 0 else None,
            "location": self.location,
            "chunk_id": self.chunk_id,
            "distance": self.distance,
            "score": self.score,
        }


def retrieve(
    query: str,
    top_k: int = DEFAULT_TOP_K,
    *,
    request_id: str | None = None,
    collection: Collection | None = None,
    embedder: Embedder = embed_texts,
) -> list[RetrievedChunk]:
    if not query.strip():
        raise ValueError("query must not be empty.")
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}.")

    operation_id = request_id or new_request_id()
    target_collection = collection or get_collection()
    if collection is None:
        remove_missing_source_chunks(collection=target_collection)
    count = target_collection.count()
    if count == 0:
        log_stage(request_id=operation_id, stage="retrieve", duration_ms=0, count=0)
        return []

    query_embedding = embedder([query], operation_id)[0]
    started = perf_counter()
    matches = target_collection.query(
        query_embeddings=[query_embedding],
        n_results=min(top_k, count),
        include=["documents", "metadatas", "distances"],
    )
    log_stage(
        request_id=operation_id,
        stage="retrieve",
        duration_ms=(perf_counter() - started) * 1000,
        count=min(top_k, count),
    )

    documents = matches.get("documents") or [[]]
    metadatas = matches.get("metadatas") or [[]]
    distances = matches.get("distances") or [[]]
    ids = matches.get("ids") or [[]]
    results: list[RetrievedChunk] = []
    for index, document in enumerate(documents[0] or []):
        if document is None:
            continue
        metadata = metadatas[0][index] or {}
        distance = float(distances[0][index])
        results.append(
            RetrievedChunk(
                id=ids[0][index],
                text=document,
                filename=str(metadata["filename"]),
                page=int(metadata["page"]),
                chunk_id=int(metadata["chunk_id"]),
                distance=distance,
                location=(
                    str(metadata["location"])
                    if metadata.get("location") is not None
                    else None
                ),
            )
        )
    return results


def list_indexed_sources(
    *,
    docs_dir: Path = DOCS_DIR,
    collection: Collection | None = None,
) -> list[dict[str, object]]:
    target_collection = collection or get_collection()
    remove_missing_source_chunks(docs_dir=docs_dir, collection=target_collection)
    records = target_collection.get(include=["metadatas"])
    chunk_counts: dict[str, int] = {}
    source_pages: dict[str, set[int]] = {}
    source_locations: dict[str, set[str]] = {}
    for metadata in records["metadatas"] or []:
        if not metadata:
            continue
        filename = str(metadata["filename"])
        chunk_counts[filename] = chunk_counts.get(filename, 0) + 1
        page = int(metadata["page"])
        if page > 0:
            source_pages.setdefault(filename, set()).add(page)
        location = metadata.get("location")
        if location:
            source_locations.setdefault(filename, set()).add(str(location))

    return [
        {
            "filename": filename,
            "chunks": chunk_counts[filename],
            "pages": sorted(source_pages.get(filename, set())),
            "locations": sorted(source_locations.get(filename, set())),
        }
        for filename in sorted(chunk_counts)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Search the local document index.")
    parser.add_argument("query", nargs="+", help="Question or search phrase")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    args = parser.parse_args()
    results = retrieve(" ".join(args.query), top_k=args.top_k)
    print(json.dumps([result.as_dict() for result in results], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
