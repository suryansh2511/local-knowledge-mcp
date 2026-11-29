"""Expose local document search and Q&A through the official MCP stdio SDK."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from src.config import DEFAULT_TOP_K
from src.observability import new_request_id
from src.qa import answer_question
from src.retriever import RetrievedChunk, list_indexed_sources, retrieve

mcp = FastMCP(
    "local-knowledge-mcp",
    instructions=(
        "Search local documents and answer questions using local documents plus "
        "web search. Prefer matching local evidence; use web results when local "
        "documents do not answer the question."
    ),
    json_response=True,
)


def _sources(chunks: list[RetrievedChunk]) -> list[dict[str, str | int | None]]:
    unique: dict[tuple[str, int, str | None], dict[str, str | int | None]] = {}
    for chunk in chunks:
        unique.setdefault(
            (chunk.filename, chunk.page, chunk.location),
            chunk.source(),
        )
    return list(unique.values())


@mcp.tool()
def search_documents(query: str, top_k: int = DEFAULT_TOP_K) -> dict[str, object]:
    """Find relevant local document passages and return each passage's source metadata."""
    request_id = new_request_id()
    chunks = retrieve(query, top_k=top_k, request_id=request_id)
    return {
        "request_id": request_id,
        "query": query,
        "results": [chunk.as_dict() for chunk in chunks],
        "sources": _sources(chunks),
    }


@mcp.tool()
def ask_documents(question: str) -> dict[str, object]:
    """Answer with indexed-document evidence and web search when relevant."""
    return answer_question(question, include_web=True)


@mcp.tool()
def list_sources() -> dict[str, object]:
    """List indexed document filenames with chunk counts and PDF page numbers."""
    return {"request_id": new_request_id(), "sources": list_indexed_sources()}


if __name__ == "__main__":
    mcp.run(transport="stdio")
