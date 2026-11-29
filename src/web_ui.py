"""Local browser interface for uploading documents and asking questions."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path, PurePosixPath
from threading import RLock
from typing import BinaryIO, Literal
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from src.config import DOCS_DIR
from src.ingest import SUPPORTED_EXTENSIONS, ingest_documents
from src.ollama_service import OllamaServiceError
from src.qa import answer_question
from src.retriever import list_indexed_sources
from src.web_search import WebSearchError

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_FILES = 10
WEB_DIR = Path(__file__).parent
_operation_lock = RLock()

app = FastAPI(title="Local Knowledge")
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost"],
)


@app.middleware("http")
async def restrict_cross_origin_writes(
    request: Request,
    call_next: RequestResponseEndpoint,
) -> Response:
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin:
            try:
                parsed_origin = urlsplit(origin)
                origin_port = parsed_origin.port
            except ValueError:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Cross-origin requests are not allowed."},
                )
            if (
                parsed_origin.scheme != "http"
                or parsed_origin.hostname not in {"127.0.0.1", "localhost"}
                or origin_port != request.url.port
            ):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Cross-origin requests are not allowed."},
                )
    return await call_next(request)


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=5_000)


class QuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=5_000)
    history: list[ConversationMessage] = Field(default_factory=list, max_length=8)


def _safe_filename(raw_filename: str | None) -> str:
    if not raw_filename:
        raise HTTPException(status_code=400, detail="A filename is required.")
    filename = PurePosixPath(raw_filename.replace("\\", "/")).name
    if not filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="The filename is invalid.")
    if Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {Path(filename).suffix or '(none)'}",
        )
    return filename


def _unused_destination(docs_dir: Path, filename: str, reserved: set[str]) -> Path:
    destination = docs_dir / filename
    if filename.casefold() not in reserved and not destination.exists():
        reserved.add(filename.casefold())
        return destination

    source = Path(filename)
    index = 2
    while True:
        candidate_name = f"{source.stem} ({index}){source.suffix}"
        destination = docs_dir / candidate_name
        if candidate_name.casefold() not in reserved and not destination.exists():
            reserved.add(candidate_name.casefold())
            return destination
        index += 1


def _save_and_index(files: list[tuple[str, BinaryIO]]) -> dict[str, object]:
    docs_dir = DOCS_DIR.expanduser().resolve()
    docs_dir.mkdir(parents=True, exist_ok=True)
    staged: list[tuple[Path, Path]] = []
    saved_paths: list[Path] = []
    reserved: set[str] = set()

    try:
        for filename, upload in files:
            destination = _unused_destination(docs_dir, filename, reserved)
            temporary_path: Path | None = None
            staged_successfully = False
            size = 0
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=docs_dir,
                    prefix=".upload-",
                    delete=False,
                ) as temporary:
                    temporary_path = Path(temporary.name)
                    while chunk := upload.read(1024 * 1024):
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail=f"{filename} exceeds the 25 MB per-file limit.",
                            )
                        temporary.write(chunk)
                if size == 0:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{filename} is empty.",
                    )
                staged.append((temporary_path, destination))
                staged_successfully = True
            finally:
                if temporary_path is not None and not staged_successfully:
                    temporary_path.unlink(missing_ok=True)

        with _operation_lock:
            for temporary_path, destination in staged:
                os.replace(temporary_path, destination)
                saved_paths.append(destination)
            try:
                result = ingest_documents(docs_dir=docs_dir)
            except OllamaServiceError as error:
                raise HTTPException(
                    status_code=503,
                    detail=f"Files were saved, but indexing failed: {error}",
                ) from error
            except (FileNotFoundError, ValueError) as error:
                raise HTTPException(
                    status_code=422,
                    detail=f"Files were saved, but indexing failed: {error}",
                ) from error

        return {
            "uploaded": [path.name for path in saved_paths],
            "files_indexed": result.files_indexed,
            "chunks_indexed": result.chunks_indexed,
            "sources": list_indexed_sources(),
        }
    finally:
        for temporary_path, _ in staged:
            temporary_path.unlink(missing_ok=True)


@app.get("/")
def home() -> FileResponse:
    return FileResponse(WEB_DIR / "web_ui.html")


@app.get("/api/sources")
def sources() -> dict[str, object]:
    with _operation_lock:
        return {"sources": list_indexed_sources()}


@app.post("/api/upload")
def upload_documents(files: list[UploadFile] = File(...)) -> dict[str, object]:
    if not files:
        raise HTTPException(status_code=400, detail="Choose at least one document.")
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Upload no more than {MAX_UPLOAD_FILES} files at a time.",
        )

    validated = [
        (_safe_filename(upload.filename), upload.file)
        for upload in files
    ]
    with _operation_lock:
        return _save_and_index(validated)


@app.post("/api/ask")
def ask(request: QuestionRequest) -> dict[str, object]:
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question must not be empty.")
    with _operation_lock:
        try:
            history = [(message.role, message.content) for message in request.history]
            return answer_question(question, include_web=True, history=history)
        except OllamaServiceError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except WebSearchError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error


def main() -> None:
    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
