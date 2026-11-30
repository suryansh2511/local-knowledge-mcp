from __future__ import annotations

import pytest

from src import web_search
from src.web_search import WebSearchError


def test_search_web_uses_multi_engine_search_and_normalizes_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    class FakeDDGS:
        def __init__(self, *, timeout: int) -> None:
            assert timeout == 10

        def text(self, query: str, **kwargs: object) -> list[dict[str, str]]:
            calls.append((query, kwargs))
            return [
                {
                    "title": "Backup advice",
                    "href": "https://example.com/backup",
                    "body": "Store backups separately.",
                },
                {
                    "title": "Unsafe link",
                    "href": "javascript:alert(1)",
                    "body": "This result must be discarded.",
                },
                {
                    "title": "No excerpt",
                    "href": "https://example.com/empty",
                    "body": "",
                },
            ]

    monkeypatch.setattr(web_search, "DDGS", FakeDDGS)

    results = web_search.search_web("  backup retention  ")

    assert calls == [
        (
            "backup retention",
            {
                "max_results": 5,
                "backend": "auto",
                "safesearch": "moderate",
            },
        )
    ]
    assert [result.as_dict() for result in results] == [
        {
            "reference": 1,
            "title": "Backup advice",
            "url": "https://example.com/backup",
            "snippet": "Store backups separately.",
        }
    ]


def test_search_web_surfaces_provider_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingDDGS:
        def __init__(self, *, timeout: int) -> None:
            del timeout

        def text(self, query: str, **kwargs: object) -> list[dict[str, str]]:
            del query, kwargs
            raise web_search.DDGSException("Search provider unavailable")

    monkeypatch.setattr(web_search, "DDGS", FailingDDGS)

    with pytest.raises(
        WebSearchError,
        match="Web search failed: auto: Search provider unavailable",
    ):
        web_search.search_web("question")


def test_search_web_treats_no_results_as_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class EmptyDDGS:
        def __init__(self, *, timeout: int) -> None:
            del timeout

        def text(self, query: str, **kwargs: object) -> list[dict[str, str]]:
            del query, kwargs
            raise web_search.DDGSException("No results found.")

    monkeypatch.setattr(web_search, "DDGS", EmptyDDGS)

    assert web_search.search_web("question") == []


def test_search_web_falls_back_to_backend_when_auto_has_no_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FallbackDDGS:
        def __init__(self, *, timeout: int) -> None:
            assert timeout == 10

        def text(self, query: str, **kwargs: object) -> list[dict[str, str]]:
            del query
            backend = str(kwargs["backend"])
            calls.append(backend)
            if backend == "auto":
                raise web_search.DDGSException("No results found.")
            return [
                {
                    "title": "Array (data structure) basics",
                    "href": "https://example.com/arrays",
                    "body": "Arrays store values accessed by index.",
                }
            ]

    monkeypatch.setattr(web_search, "DDGS", FallbackDDGS)

    results = web_search.search_web("what is an array")

    assert calls == ["auto", "yahoo"]
    assert results[0].title == "Array (data structure) basics"


def test_array_definition_search_filters_tangential_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class ArrayDefinitionDDGS:
        def __init__(self, *, timeout: int) -> None:
            assert timeout == 10

        def text(self, query: str, **kwargs: object) -> list[dict[str, str]]:
            del kwargs
            calls.append(query)
            return [
                {
                    "title": "Ankara",
                    "href": "https://example.com/ankara",
                    "body": "Ankara is the capital of Turkey.",
                },
                {
                    "title": "Stride of an array",
                    "href": "https://example.com/stride",
                    "body": "Stride describes memory access.",
                },
                {
                    "title": "Array (data structure)",
                    "href": "https://example.com/array",
                    "body": "An array is a data structure that stores indexed elements.",
                },
            ]

    monkeypatch.setattr(web_search, "DDGS", ArrayDefinitionDDGS)

    results = web_search.search_web("What is an array?")

    assert calls == ["array data structure"]
    assert [result.title for result in results] == ["Array (data structure)"]


def test_search_web_retries_a_simplified_query_when_exact_query_has_no_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    class SimplifiedQueryDDGS:
        def __init__(self, *, timeout: int) -> None:
            assert timeout == 10

        def text(self, query: str, **kwargs: object) -> list[dict[str, str]]:
            backend = str(kwargs["backend"])
            calls.append((query, backend))
            if query != "rich dad poor dad":
                raise web_search.DDGSException("No results found.")
            return [
                {
                    "title": "Rich Dad Poor Dad",
                    "href": "https://example.com/rich-dad-poor-dad",
                    "body": "The book explains financial literacy.",
                }
            ]

    monkeypatch.setattr(web_search, "DDGS", SimplifiedQueryDDGS)

    results = web_search.search_web("what is 'rich dad, poor dad' book about?")

    assert calls == [
        ("what is 'rich dad, poor dad' book about?", "auto"),
        ("what is 'rich dad, poor dad' book about?", "yahoo"),
        ("rich dad poor dad", "auto"),
    ]
    assert results[0].title == "Rich Dad Poor Dad"
