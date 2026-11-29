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
from src.retriever import RetrievedChunk, retrieve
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
