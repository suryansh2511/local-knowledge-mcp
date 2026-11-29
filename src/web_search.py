"""Search the web for short excerpts to ground browser-chat answers."""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from ddgs import DDGS
from ddgs.exceptions import DDGSException

MAX_WEB_RESULTS = 5
SEARCH_BACKENDS = ("auto", "yahoo")


def _query_variants(query: str) -> list[str]:
    variants = [query]
    normalized = re.sub(r"[^\w\s-]", " ", query)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    simplified = re.sub(
        r"^(?:what|who|where|when|why|how)\s+(?:is|are|was|were|does|do|did)\s+",
        "",
        normalized,
        flags=re.IGNORECASE,
    )
    simplified = re.sub(r"\b(?:the\s+)?book\s+about\b|\babout\b$", "", simplified, flags=re.I)
    simplified = re.sub(r"\s+", " ", simplified).strip()
    if simplified and simplified.casefold() != query.casefold():
        variants.append(simplified)
    return variants


class WebSearchError(RuntimeError):
    """Raised when the web search provider cannot complete a search."""


@dataclass(frozen=True, slots=True)
class WebSearchResult:
    reference: int
    title: str
    url: str
    snippet: str

    def as_dict(self) -> dict[str, int | str]:
        return {
            "reference": self.reference,
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
        }


def search_web(query: str) -> list[WebSearchResult]:
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValueError("query must not be empty.")

    results: list[dict[str, object]] = []
    errors: list[str] = []
    for candidate in _query_variants(cleaned_query):
        for backend in SEARCH_BACKENDS:
            try:
                results = DDGS(timeout=10).text(
                    candidate,
                    max_results=MAX_WEB_RESULTS,
                    backend=backend,
                    safesearch="moderate",
                )
            except DDGSException as error:
                if str(error) != "No results found.":
                    errors.append(f"{backend}: {error}")
                continue
            if results:
                break
        if results:
            break
    if not results and errors:
        raise WebSearchError(f"Web search failed: {'; '.join(errors)}")

    normalized: list[WebSearchResult] = []
    for result in results:
        url = str(result.get("href", "")).strip()
        try:
            parsed_url = urlsplit(url)
        except ValueError:
            continue
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            continue

        title = str(result.get("title", "")).strip() or parsed_url.netloc
        snippet = str(result.get("body", "")).strip()
        if not snippet:
            continue
        normalized.append(
            WebSearchResult(
                reference=len(normalized) + 1,
                title=title,
                url=url,
                snippet=snippet,
            )
        )
    return normalized
