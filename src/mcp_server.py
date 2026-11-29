"""Expose local document search and Q&A through the official MCP stdio SDK."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from src.config import DEFAULT_TOP_K
from src.observability import new_request_id
from src.qa import answer_question
from src.retriever import RetrievedChunk, list_indexed_sources, retrieve

mcp = FastMCP(
    "local-knowledge-mcp",
    instructions="Search and answer questions using the user's locally indexed knowledge sources.",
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
    """Answer from indexed documents only and return the cited source filenames/pages."""
    return answer_question(question)


@mcp.tool()
def list_sources() -> dict[str, object]:
    """List indexed document filenames with chunk counts and PDF page numbers."""
    return {"request_id": new_request_id(), "sources": list_indexed_sources()}


if __name__ == "__main__":
    mcp.run(transport="stdio")
