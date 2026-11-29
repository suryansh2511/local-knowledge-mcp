from pathlib import Path

from fastapi.testclient import TestClient

from src import web_ui
from src.ingest import IngestResult


def test_upload_indexes_files_and_avoids_overwriting(
    tmp_path: Path,
    monkeypatch,
) -> None:
    docs_dir = tmp_path / "docs"
    monkeypatch.setattr(web_ui, "DOCS_DIR", docs_dir)
    monkeypatch.setattr(
        web_ui,
        "ingest_documents",
        lambda docs_dir: IngestResult(
            files_indexed=len(list(docs_dir.glob("*.md"))),
            chunks_indexed=2,
            stale_chunks_removed=0,
        ),
    )
    monkeypatch.setattr(
        web_ui,
        "list_indexed_sources",
        lambda: [{"filename": "notes.md", "chunks": 1}],
    )

    client = TestClient(web_ui.app, base_url="http://127.0.0.1")
    response = client.post(
        "/api/upload",
        files=[
            ("files", ("../notes.md", b"first document", "text/markdown")),
            ("files", ("notes.md", b"second document", "text/markdown")),
        ],
    )

    assert response.status_code == 200
    assert response.json()["uploaded"] == ["notes.md", "notes (2).md"]
    assert response.json()["files_indexed"] == 2
    assert (docs_dir / "notes.md").read_bytes() == b"first document"
    assert (docs_dir / "notes (2).md").read_bytes() == b"second document"


def test_upload_rejects_unsupported_file_without_saving(
    tmp_path: Path,
    monkeypatch,
) -> None:
    docs_dir = tmp_path / "docs"
    monkeypatch.setattr(web_ui, "DOCS_DIR", docs_dir)

    response = TestClient(web_ui.app, base_url="http://127.0.0.1").post(
        "/api/upload",
        files=[("files", ("payload.exe", b"not supported", "application/octet-stream"))],
    )

    assert response.status_code == 400
    assert not docs_dir.exists()


def test_ask_endpoint_returns_grounded_answer_and_sources(monkeypatch) -> None:
    calls = []
    expected = {
        "answer": "Backups are retained for 30 days [policy.md].",
        "sources": [{"filename": "policy.md", "page": None, "location": None}],
        "web_sources": [
            {
                "reference": 1,
                "title": "Backup guidance",
                "url": "https://example.com/backup",
                "snippet": "Keep backups for 30 days.",
            }
        ],
    }
    def fake_answer_question(question, *, include_web, history):
        calls.append((question, include_web, history))
        return expected

    monkeypatch.setattr(web_ui, "answer_question", fake_answer_question)

    response = TestClient(web_ui.app, base_url="http://127.0.0.1").post(
        "/api/ask",
        json={
            "question": "  How long are backups kept?  ",
            "history": [{"role": "user", "content": "What is the backup policy?"}],
        },
    )

    assert response.status_code == 200
    assert response.json() == expected
    assert calls == [
        ("How long are backups kept?", True, [("user", "What is the backup policy?")])
    ]


def test_write_endpoints_reject_cross_origin_requests() -> None:
    response = TestClient(
        web_ui.app,
        base_url="http://127.0.0.1",
    ).post(
        "/api/ask",
        headers={"Origin": "https://example.com"},
        json={"question": "Question"},
    )

    assert response.status_code == 403
