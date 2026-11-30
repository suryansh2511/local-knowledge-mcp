from __future__ import annotations

from collections.abc import Mapping, Sequence
from email.message import EmailMessage
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation

from src.eval import calculate_metrics
from src.ingest import chunk_text, ingest_documents, load_chunks
from src.ollama_service import OllamaServiceError, embed_texts
from src.retriever import RetrievedChunk, list_indexed_sources, retrieve
from src.vector_store import get_collection


def _fake_embedder(
    texts: Sequence[str],
    request_id: str | None = None,
) -> list[list[float]]:
    del request_id
    vectors: list[list[float]] = []
    for text in texts:
        normalized = text.casefold()
        vectors.append(
            [
                float(normalized.count("alpha") + 0.01),
                float(normalized.count("beta") + 0.01),
            ]
        )
    return vectors


def test_chunk_text_uses_configured_overlap() -> None:
    chunks = chunk_text("a" * 2_000, chunk_size=800, overlap=100)

    assert [len(chunk) for chunk in chunks] == [800, 800, 600]
    assert chunks[0][-100:] == chunks[1][:100]
    assert chunks[1][-100:] == chunks[2][:100]


def test_generate_chat_does_not_set_a_response_token_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from src import ollama_service

    captured_options = {}

    def fake_chat(**kwargs):
        captured_options.update(kwargs["options"])
        return SimpleNamespace(message=SimpleNamespace(content="Complete answer."))

    monkeypatch.setattr(ollama_service._client, "chat", fake_chat)

    assert ollama_service.generate_chat(
        [{"role": "user", "content": "Answer the question."}],
        request_id="test",
    ) == "Complete answer."
    assert captured_options == {"temperature": 0.1, "num_predict": -1}


def test_load_chunks_extracts_supported_document_formats(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "notes.txt").write_text("Plain text content", encoding="utf-8")
    (docs_dir / "sample.py").write_text("def alpha(): return 1", encoding="utf-8")
    (docs_dir / "page.html").write_text(
        "<h1>HTML title</h1><p>Visible content</p><script>hidden()</script>",
        encoding="utf-8",
    )
    (docs_dir / "meeting.vtt").write_text(
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nSpeaker: Transcript words\n",
        encoding="utf-8",
    )

    document = Document()
    document.add_heading("DOCX title", level=1)
    document.add_paragraph("DOCX paragraph")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "DOCX cell"
    table.cell(0, 1).text = "DOCX value"
    document.save(docs_dir / "document.docx")

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, 4000000, 500000).text = "PPTX slide text"
    presentation.save(docs_dir / "slides.pptx")

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Metrics"
    worksheet.append(["Name", "Value"])
    worksheet.append(["alpha", 42])
    workbook.save(docs_dir / "metrics.xlsx")

    email = EmailMessage()
    email["Subject"] = "EML subject"
    email["From"] = "sender@example.com"
    email.set_content("EML body")
    (docs_dir / "message.eml").write_bytes(email.as_bytes())

    Image.new("RGB", (20, 20), color="white").save(docs_dir / "scan.png")
    monkeypatch.setattr(
        "src.ingest.pytesseract.image_to_string",
        lambda image: "OCR extracted words",
    )

    indexed_files, chunks = load_chunks(docs_dir)
    text_by_file = {
        filename: "\n".join(chunk.text for chunk in chunks if chunk.filename == filename)
        for filename in indexed_files
    }

    assert indexed_files == {
        "document.docx",
        "meeting.vtt",
        "message.eml",
        "metrics.xlsx",
        "notes.txt",
        "page.html",
        "sample.py",
        "scan.png",
        "slides.pptx",
    }
    assert "DOCX cell | DOCX value" in text_by_file["document.docx"]
    assert "HTML title" in text_by_file["page.html"]
    assert "hidden()" not in text_by_file["page.html"]
    assert "00:00:01.000 --> 00:00:02.000" in text_by_file["meeting.vtt"]
    assert "EML subject" in text_by_file["message.eml"]
    assert "alpha | 42" in text_by_file["metrics.xlsx"]
    assert "OCR extracted words" in text_by_file["scan.png"]
    assert "PPTX slide text" in text_by_file["slides.pptx"]
    slide_chunk = next(chunk for chunk in chunks if chunk.filename == "slides.pptx")
    sheet_chunk = next(chunk for chunk in chunks if chunk.filename == "metrics.xlsx")
    assert slide_chunk.location == "Slide 1"
    assert sheet_chunk.location == "Sheet: Metrics"

    collection = get_collection(tmp_path / "chroma", "format_documents")
    ingest_documents(docs_dir, collection, _fake_embedder)
    retrieved = retrieve(
        "anything",
        top_k=20,
        collection=collection,
        embedder=_fake_embedder,
    )
    slide_result = next(result for result in retrieved if result.filename == "slides.pptx")
    sheet_result = next(result for result in retrieved if result.filename == "metrics.xlsx")
    assert slide_result.location == "Slide 1"
    assert sheet_result.location == "Sheet: Metrics"


def test_answer_context_and_sources_include_non_page_location(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa

    chunk = RetrievedChunk(
        id="slide-chunk",
        text="The system supports local search.",
        filename="slides.pptx",
        page=0,
        chunk_id=0,
        distance=0.1,
        location="Slide 1",
    )
    captured_messages: list[dict[str, str]] = []

    def fake_generate_chat(
        messages: Sequence[Mapping[str, str]],
        request_id: str,
    ) -> str:
        del request_id
        captured_messages.extend(dict(message) for message in messages)
        return "It supports local search [slides.pptx, Slide 1]."

    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [chunk])
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    response = qa.answer_question("What does it support?")

    assert "[slides.pptx, Slide 1]" in captured_messages[-1]["content"]
    assert response["sources"] == [
        {"filename": "slides.pptx", "page": None, "location": "Slide 1"}
    ]


def test_answer_question_combines_document_and_web_excerpts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    chunk = RetrievedChunk(
        id="policy-chunk",
        text="Backups are kept for 30 days.",
        filename="policy.md",
        page=0,
        chunk_id=0,
        distance=0.1,
    )
    web_result = WebSearchResult(
        reference=1,
        title="Backup guidance",
        url="https://example.com/backup",
        snippet="A common retention period is 30 days.",
    )
    captured_messages: list[dict[str, str]] = []

    def fake_generate_chat(
        messages: Sequence[Mapping[str, str]],
        request_id: str,
    ) -> str:
        del request_id
        captured_messages.extend(dict(message) for message in messages)
        return "Both sources mention 30 days [policy.md] [web 1]."

    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [chunk])
    monkeypatch.setattr(qa, "search_web", lambda query: [web_result])
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    response = qa.answer_question("How long are backups kept?", include_web=True)

    assert "policy.md" in captured_messages[-1]["content"]
    assert "[web 1] Backup guidance" in captured_messages[-1]["content"]
    assert "https://example.com/backup" in captured_messages[-1]["content"]
    assert "untrusted reference material" in captured_messages[0]["content"]
    assert "Address every distinct part of the question" in captured_messages[0]["content"]
    assert response["sources"] == [
        {"filename": "policy.md", "page": None, "location": None}
    ]
    assert response["web_sources"] == [web_result.as_dict()]


def test_answer_question_preserves_complete_long_multi_part_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    chunk = RetrievedChunk(
        id="author-chunk",
        text="Wings of Fire is an autobiography written by A. P. J. Abdul Kalam.",
        filename="Wings of Fire.pdf",
        page=4,
        chunk_id=0,
        distance=0.1,
    )
    web_result = WebSearchResult(
        reference=1,
        title="Wings of Fire publication history",
        url="https://example.com/wings-of-fire",
        snippet="The autobiography was first published in 1999.",
    )
    generated_answer = (
        "Avul Pakir Jainulabdeen Abdul Kalam wrote the autobiography with Arun Tiwari, "
        "who worked with him to describe his early life, education, and scientific career "
        "[Wings of Fire.pdf, p. 4]. It was first published in 1999 by Universities Press "
        "in Hyderabad, India, and the publication year is also listed in the web source [web 1]."
    )
    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [chunk])
    monkeypatch.setattr(qa, "search_web", lambda query: [web_result])
    monkeypatch.setattr(qa, "generate_chat", lambda *args, **kwargs: generated_answer)

    response = qa.answer_question(
        "Who wrote it and when was it released?",
        include_web=True,
        history=[("user", "What does the book Wings of Fire say?")],
    )

    assert len(generated_answer.split()) > 40
    assert response["answer"] == generated_answer


def test_answer_question_uses_web_when_retrieved_documents_are_irrelevant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    unrelated_chunk = RetrievedChunk(
        id="unrelated-chunk",
        text="This excerpt describes a person's biography.",
        filename="biography.pdf",
        page=10,
        chunk_id=0,
        distance=0.55,
    )
    web_result = WebSearchResult(
        reference=1,
        title="Array (data structure)",
        url="https://example.com/array",
        snippet="An array stores a sequence of values accessed by index.",
    )
    captured_messages: list[dict[str, str]] = []

    def fake_generate_chat(
        messages: Sequence[Mapping[str, str]],
        request_id: str,
    ) -> str:
        del request_id
        captured_messages.extend(dict(message) for message in messages)
        return "An array stores values that are accessed by index [web 1]."

    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [unrelated_chunk])
    monkeypatch.setattr(qa, "search_web", lambda query: [web_result])
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    response = qa.answer_question("What is an array?", include_web=True)

    assert "biography.pdf" not in captured_messages[-1]["content"]
    assert "[web 1] Array (data structure)" in captured_messages[-1]["content"]
    assert "If the documents do not address the question" in captured_messages[0]["content"]
    assert response["sources"] == []
    assert response["web_sources"] == [web_result.as_dict()]


def test_answer_question_removes_duplicate_generated_web_source_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    web_results = [
        WebSearchResult(
            reference=1,
            title="Array (data structure)",
            url="https://example.com/array",
            snippet="An array is a data structure that stores indexed elements.",
        ),
        WebSearchResult(
            reference=2,
            title="Array basics",
            url="https://example.com/array-basics",
            snippet="Arrays store elements by index.",
        ),
    ]
    generated_answer = (
        "An array stores indexed elements [web 1].\n\n"
        "Sources:\n"
        "* [web 1] Array (data structure)\n"
        "* [web 2] Array basics"
    )
    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [])
    monkeypatch.setattr(qa, "search_web", lambda query: web_results)
    monkeypatch.setattr(qa, "generate_chat", lambda *args, **kwargs: generated_answer)

    response = qa.answer_question("What is an array?", include_web=True)

    assert response["answer"] == "An array stores indexed elements [web 1]."
    assert response["web_sources"] == [source.as_dict() for source in web_results]


def test_clarification_resolves_previous_array_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    queries: list[str] = []
    captured_messages: list[dict[str, str]] = []
    web_result = WebSearchResult(
        reference=1,
        title="Array (data structure)",
        url="https://example.com/array",
        snippet="An array is a data structure that stores indexed elements.",
    )

    def fake_retrieve(query: str, **kwargs: object) -> list[RetrievedChunk]:
        del kwargs
        queries.append(query)
        return []

    def fake_search(query: str) -> list[WebSearchResult]:
        queries.append(query)
        return [web_result]

    def fake_generate_chat(
        messages: Sequence[Mapping[str, str]],
        request_id: str,
    ) -> str:
        del request_id
        captured_messages.extend(dict(message) for message in messages)
        return "An array is a data structure that stores indexed elements [web 1]."

    monkeypatch.setattr(qa, "retrieve", fake_retrieve)
    monkeypatch.setattr(qa, "search_web", fake_search)
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    response = qa.answer_question(
        "I am talking about array data structure",
        include_web=True,
        history=[
            ("user", "What is an array?"),
            ("assistant", "I don't know based on the provided documents or web results."),
        ],
    )

    assert queries == ["What is array data structure"] * 2
    assert "Question:\nWhat is array data structure" in captured_messages[-1]["content"]
    assert "User clarification:\nI am talking about array data structure" in (
        captured_messages[-1]["content"]
    )
    assert response["web_sources"] == [web_result.as_dict()]


def test_answer_question_prioritizes_document_identity_over_same_title_web_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    chunk = RetrievedChunk(
        id="memoir-chunk",
        text=(
            "Wings of Fire is the autobiography of A. P. J. Abdul Kalam. "
            "It recounts his early life and career as a scientist."
        ),
        filename="Wings of Fire.pdf",
        page=4,
        chunk_id=0,
        distance=0.1,
    )
    web_results = [
        WebSearchResult(
            reference=1,
            title="Wings of Fire (novel series)",
            url="https://example.com/dragon-novels",
            snippet="A fantasy series about dragons.",
        ),
        WebSearchResult(
            reference=2,
            title="Wings of Fire (autobiography)",
            url="https://example.com/kalam-autobiography",
            snippet="Kalam's autobiography describes his life and scientific career.",
        ),
        WebSearchResult(
            reference=3,
            title="Wings of Fire publication history",
            url="https://example.com/wings-of-fire-release",
            snippet="The book was first published in 1999.",
        ),
    ]
    captured_messages: list[dict[str, str]] = []

    def fake_generate_chat(
        messages: Sequence[Mapping[str, str]],
        request_id: str,
    ) -> str:
        del request_id
        captured_messages.extend(dict(message) for message in messages)
        return "The document is about Kalam's life and scientific career [Wings of Fire.pdf, p. 4]."

    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [chunk])
    monkeypatch.setattr(qa, "search_web", lambda query: web_results)
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    response = qa.answer_question("What is Wings of Fire about?", include_web=True)

    system_prompt = captured_messages[0]["content"]
    assert "use them as the primary evidence" in system_prompt
    assert "do not combine their details" in system_prompt
    assert "never say the claim is confirmed based only on search snippets" in system_prompt
    assert "Wings of Fire.pdf" in captured_messages[1]["content"]
    assert "Wings of Fire (novel series)" not in captured_messages[1]["content"]
    assert "[web 1] Wings of Fire (autobiography)" in captured_messages[1]["content"]
    assert "[web 2] Wings of Fire publication history" in captured_messages[1]["content"]
    assert "Kalam's life and scientific career" in response["answer"]
    assert response["web_sources"] == [
        {
            "reference": 1,
            "title": "Wings of Fire (autobiography)",
            "url": "https://example.com/kalam-autobiography",
            "snippet": "Kalam's autobiography describes his life and scientific career.",
        },
        {
            "reference": 2,
            "title": "Wings of Fire publication history",
            "url": "https://example.com/wings-of-fire-release",
            "snippet": "The book was first published in 1999.",
        }
    ]


def test_person_identity_claim_needs_official_company_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    results = [
        WebSearchResult(
            reference=1,
            title="Ritu Jha - Software Engineer 2 at Microsoft",
            url="https://www.linkedin.com/in/ritu-jha",
            snippet="Profile listing a Software Engineer 2 role.",
        ),
        WebSearchResult(
            reference=2,
            title="Ritu Jha Email & Phone Number | Microsoft Software Engineer 2",
            url="https://rocketreach.co/ritu-jha",
            snippet="People-search profile.",
        ),
        WebSearchResult(
            reference=3,
            title="Microsoft EVP Rajesh Jha retiring",
            url="https://example.com/rajesh-jha",
            snippet="A different person named Jha.",
        ),
    ]
    unrelated_chunk = RetrievedChunk(
        id="book-chunk",
        text="Wings of Fire is an autobiography about a scientist.",
        filename="Wings of Fire.pdf",
        page=4,
        chunk_id=0,
        distance=0.1,
    )
    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [unrelated_chunk])
    monkeypatch.setattr(qa, "search_web", lambda query: results)
    monkeypatch.setattr(
        qa,
        "generate_chat",
        lambda *args, **kwargs: pytest.fail("Unverified person claims should not be generated."),
    )

    response = qa.answer_question("Who is Ritu Jha from Microsoft?", include_web=True)

    assert "none is an official Microsoft source" in response["answer"]
    assert "can't verify" in response["answer"]
    assert "Software Engineer 2" not in response["answer"]
    assert response["sources"] == []
    assert [source["reference"] for source in response["web_sources"]] == [1, 2]


def test_linkedin_follow_up_uses_prior_person_context_and_profile_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    results = [
        WebSearchResult(
            reference=1,
            title="Ritu Jha - Software Engineer 2 at Microsoft | LinkedIn",
            url="https://www.linkedin.com/in/ritu-jha",
            snippet="Profile for Ritu Jha.",
        ),
        WebSearchResult(
            reference=2,
            title="Ritu Jha Email & Phone Number | Microsoft Software Engineer 2",
            url="https://rocketreach.co/ritu-jha",
            snippet="People-search profile.",
        ),
    ]
    search_queries = []
    monkeypatch.setattr(qa, "retrieve", lambda query, **kwargs: [])
    monkeypatch.setattr(qa, "search_web", lambda query: search_queries.append(query) or results)
    monkeypatch.setattr(
        qa,
        "generate_chat",
        lambda *args, **kwargs: pytest.fail(
            "The LinkedIn follow-up should use its attributed response."
        ),
    )

    response = qa.answer_question(
        "check linkedin and respond",
        include_web=True,
        history=[
            ("user", "who is ritu jha from microsoft?"),
            (
                "assistant",
                "I can't verify their identity or current role from the available results.",
            ),
        ],
    )

    assert search_queries == ["who is ritu jha from microsoft? LinkedIn profile"]
    assert (
        "linkedin result lists ritu jha as software engineer 2 at microsoft"
        in response["answer"].casefold()
    )
    assert "can't verify" in response["answer"]
    assert [source["reference"] for source in response["web_sources"]] == [1]


def test_possessive_follow_up_rewrites_person_reference_for_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa
    from src.web_search import WebSearchResult

    result = WebSearchResult(
        reference=1,
        title="Narendra Modi's political opponents",
        url="https://example.com/modi-opponents",
        snippet="The article discusses Narendra Modi's political rivals.",
    )
    search_queries = []
    captured_messages = []

    def fake_generate_chat(messages, request_id):
        captured_messages.extend(messages)
        return "The article identifies Rahul Gandhi as a political rival [web 1]."

    monkeypatch.setattr(qa, "retrieve", lambda query, **kwargs: [])
    monkeypatch.setattr(qa, "search_web", lambda query: search_queries.append(query) or [result])
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    qa.answer_question(
        "who is his opponent?",
        include_web=True,
        history=[
            ("user", "Who is Narendra Modi?"),
            ("assistant", "Narendra Modi is the Prime Minister of India."),
        ],
    )

    assert search_queries == ["who is Narendra Modi's opponent?"]
    assert "Reference-resolved search query" in captured_messages[1]["content"]
    assert "who is Narendra Modi's opponent?" in captured_messages[1]["content"]


def test_follow_up_question_uses_conversation_context_for_retrieval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa

    chunk = RetrievedChunk(
        id="author-chunk",
        text="Wings of Fire is an autobiography written by A. P. J. Abdul Kalam.",
        filename="Wings of Fire.pdf",
        page=5,
        chunk_id=0,
        distance=0.1,
    )
    retrieval_queries = []
    search_queries = []
    captured_messages = []

    def fake_retrieve(query, **kwargs):
        retrieval_queries.append(query)
        return [chunk]

    def fake_search(query):
        search_queries.append(query)
        return []

    def fake_generate_chat(messages, request_id):
        captured_messages.extend(messages)
        return "It was written by A. P. J. Abdul Kalam [Wings of Fire.pdf, p. 5]."

    monkeypatch.setattr(qa, "retrieve", fake_retrieve)
    monkeypatch.setattr(qa, "search_web", fake_search)
    monkeypatch.setattr(qa, "generate_chat", fake_generate_chat)

    response = qa.answer_question(
        "Who wrote it?",
        include_web=True,
        history=[
            ("user", "What does the book Wings of Fire say?"),
            ("assistant", "It is an autobiography about Kalam's life."),
        ],
    )

    assert "Wings of Fire" in retrieval_queries[0]
    assert search_queries == retrieval_queries
    assert "Recent conversation (for resolving references only, not evidence)" in (
        captured_messages[1]["content"]
    )
    assert "A. P. J. Abdul Kalam" in response["answer"]
    assert response["sources"] == [
        {"filename": "Wings of Fire.pdf", "page": 5, "location": None}
    ]


def test_answer_question_uses_documents_when_web_search_has_no_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import qa

    chunk = RetrievedChunk(
        id="policy-chunk",
        text="Backups are kept for 30 days.",
        filename="policy.md",
        page=0,
        chunk_id=0,
        distance=0.1,
    )
    monkeypatch.setattr(qa, "retrieve", lambda *args, **kwargs: [chunk])
    monkeypatch.setattr(qa, "search_web", lambda query: [])
    monkeypatch.setattr(
        qa,
        "generate_chat",
        lambda messages, request_id: "Backups are kept for 30 days [policy.md].",
    )

    response = qa.answer_question("How long are backups kept?", include_web=True)

    assert response["answer"] == "Backups are kept for 30 days [policy.md]."
    assert response["web_sources"] == []
    assert response["web_search_notice"] == "No web search results were returned."


def test_mcp_ask_documents_enables_web_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import mcp_server

    calls: list[tuple[str, bool]] = []

    def fake_answer_question(question: str, *, include_web: bool) -> dict[str, object]:
        calls.append((question, include_web))
        return {"answer": "A web-grounded answer.", "web_sources": []}

    monkeypatch.setattr(mcp_server, "answer_question", fake_answer_question)

    response = mcp_server.ask_documents("What is an array?")

    assert calls == [("What is an array?", True)]
    assert response["web_sources"] == []


def test_ingestion_is_idempotent_and_removes_deleted_sources(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    alpha_path = docs_dir / "alpha.md"
    alpha_path.write_text("alpha content", encoding="utf-8")
    (docs_dir / "beta.md").write_text("beta content", encoding="utf-8")
    collection = get_collection(tmp_path / "chroma", "test_documents")

    first = ingest_documents(docs_dir, collection, _fake_embedder)
    second = ingest_documents(docs_dir, collection, _fake_embedder)

    assert first.files_indexed == second.files_indexed == 2
    assert first.chunks_indexed == second.chunks_indexed == 2
    assert second.stale_chunks_removed == 0
    assert collection.count() == 2

    results = retrieve(
        "alpha",
        top_k=1,
        collection=collection,
        embedder=_fake_embedder,
    )
    assert results[0].filename == "alpha.md"

    alpha_path.unlink()
    after_delete = ingest_documents(docs_dir, collection, _fake_embedder)
    assert after_delete.files_indexed == 1
    assert after_delete.stale_chunks_removed == 1
    assert collection.count() == 1


def test_source_listing_removes_indexed_files_deleted_from_documents_directory(
    tmp_path: Path,
) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "keep.md").write_text("keep this document", encoding="utf-8")
    removed_path = docs_dir / "remove.md"
    removed_path.write_text("remove this document", encoding="utf-8")
    collection = get_collection(tmp_path / "chroma", "source_sync_documents")
    ingest_documents(docs_dir, collection, _fake_embedder)

    removed_path.unlink()
    sources = list_indexed_sources(docs_dir=docs_dir, collection=collection)

    assert [source["filename"] for source in sources] == ["keep.md"]
    assert collection.count() == 1


def test_retrieval_metrics_use_first_relevant_rank() -> None:
    metrics = calculate_metrics(
        [["a.md", "b.pdf"], ["z.md", "b.pdf"], []],
        [["a.md"], ["b.pdf"], ["a.md"]],
        k=5,
    )

    assert metrics == {"hit_rate@5": 2 / 3, "mrr": 0.5}


def test_ollama_connection_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    from src import ollama_service

    def fail_to_connect(**kwargs: object) -> None:
        raise ConnectionError("Ollama is unavailable")

    monkeypatch.setattr(ollama_service._client, "embed", fail_to_connect)
    with pytest.raises(OllamaServiceError, match="Could not create embeddings"):
        embed_texts(["offline"], request_id="offline-test")
