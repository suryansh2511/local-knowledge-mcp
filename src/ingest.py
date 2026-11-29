"""Load supported documents, chunk them, and upsert them into ChromaDB."""

from __future__ import annotations

import argparse
import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader
from chromadb.api.models.Collection import Collection
from docx import Document
from openpyxl import load_workbook
from PIL import Image, ImageOps
from pptx import Presentation
import pytesseract

from src.config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    DOCS_DIR,
    EMBEDDING_BATCH_SIZE,
)
from src.observability import new_request_id
from src.ollama_service import embed_texts
from src.vector_store import get_collection

Embedder = Callable[[Sequence[str], str | None], list[list[float]]]
logger = logging.getLogger("local_rag")

SOURCE_CODE_EXTENSIONS = {
    ".c", ".cc", ".cpp", ".cs", ".css", ".cxx", ".go", ".h", ".hpp",
    ".java", ".js", ".jsx", ".kt", ".kts", ".php",
    ".py", ".pyi", ".r", ".rb", ".rs", ".scala", ".scss", ".sh",
    ".sql", ".swift", ".ts", ".tsx", ".xml", ".yaml", ".yml",
}
IMAGE_EXTENSIONS = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
SUPPORTED_EXTENSIONS = {
    ".docx", ".eml", ".html", ".htm", ".markdown", ".md", ".pdf", ".pptx",
    ".srt", ".txt", ".vtt", ".xlsx", ".xlsm",
} | IMAGE_EXTENSIONS | SOURCE_CODE_EXTENSIONS


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    text: str
    filename: str
    page: int
    chunk_id: int
    id: str
    location: str | None = None

    def metadata(self) -> dict[str, str | int]:
        metadata: dict[str, str | int] = {
            "filename": self.filename,
            "page": self.page,
            "chunk_id": self.chunk_id,
        }
        if self.location:
            metadata["location"] = self.location
        return metadata


@dataclass(frozen=True, slots=True)
class IngestResult:
    files_indexed: int
    chunks_indexed: int
    stale_chunks_removed: int


def remove_missing_source_chunks(
    docs_dir: Path | None = None,
    collection: Collection | None = None,
) -> int:
    root = (docs_dir if docs_dir is not None else DOCS_DIR).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Document directory does not exist: {root}")

    current_files = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    }
    target_collection = collection or get_collection()
    existing = target_collection.get(include=["metadatas"])
    stale_ids = [
        record_id
        for record_id, metadata in zip(
            existing["ids"],
            existing["metadatas"] or [],
        )
        if metadata
        and isinstance(metadata.get("filename"), str)
        and metadata["filename"] not in current_files
    ]
    if stale_ids:
        target_collection.delete(ids=sorted(stale_ids))
        logger.info(
            "stale_source_chunks_removed",
            extra={"chunks_removed": len(stale_ids)},
        )
    return len(stale_ids)


def chunk_text(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and overlap must be smaller than it.")

    content = text.strip()
    if not content:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(content):
        end = min(start + chunk_size, len(content))
        chunk = content[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(content):
            break
        start = end - overlap
    return chunks


def _chunk_id(
    filename: str,
    page: int,
    chunk_index: int,
    location: str | None = None,
) -> str:
    if location:
        stable_key = f"{filename}\0{location}\0{chunk_index}".encode("utf-8")
    else:
        stable_key = f"{filename}\0{page}\0{chunk_index}".encode("utf-8")
    return hashlib.sha256(stable_key).hexdigest()


class _HTMLTextExtractor(HTMLParser):
    _ignored_tags = {"script", "style", "noscript", "template"}
    _block_tags = {
        "address", "article", "aside", "blockquote", "br", "dd", "div", "dl",
        "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
        "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol",
        "p", "pre", "section", "table", "td", "th", "tr", "ul",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._ignored_stack:
            self._ignored_stack.append(tag)
        elif tag in self._ignored_tags:
            self._ignored_stack.append(tag)
        elif tag in self._block_tags:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._ignored_stack:
            if tag in self._ignored_stack:
                reverse_index = self._ignored_stack[::-1].index(tag)
                del self._ignored_stack[len(self._ignored_stack) - reverse_index - 1 :]
        elif tag in self._block_tags:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_stack:
            self.parts.append(data)


_TRANSCRIPT_TIMESTAMP = re.compile(
    r"^\s*(\d{2}:\d{2}(?::\d{2})?[,.]\d{3})\s+-->\s+"
    r"(\d{2}:\d{2}(?::\d{2})?[,.]\d{3})(?:\s+.*)?$"
)


def _read_transcript(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    cues: list[str] = []
    current_time: str | None = None
    current_text: list[str] = []

    def flush() -> None:
        nonlocal current_time, current_text
        if current_text:
            caption = " ".join(line.strip() for line in current_text if line.strip())
            if caption:
                cues.append(f"[{current_time}] {caption}" if current_time else caption)
        current_time = None
        current_text = []

    for line in lines:
        timestamp = _TRANSCRIPT_TIMESTAMP.match(line)
        if timestamp:
            flush()
            current_time = f"{timestamp.group(1)} --> {timestamp.group(2)}"
        elif not line.strip():
            flush()
        elif line.strip().upper() == "WEBVTT" or line.strip().startswith(
            ("NOTE", "STYLE", "REGION")
        ):
            continue
        elif line.strip().isdigit():
            continue
        else:
            current_text.append(re.sub(r"</?[^>]+>", "", line).strip())
    flush()
    return "\n".join(cues)


def _read_email(path: Path) -> str:
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    headers = [
        f"{name}: {message[name]}"
        for name in ("Subject", "From", "To", "Date")
        if message[name]
    ]
    body_parts: list[str] = []
    for part in message.walk():
        if part.get_content_disposition() == "attachment":
            continue
        if part.get_content_type() == "text/plain":
            content = part.get_content()
            if isinstance(content, str) and content.strip():
                body_parts.append(content.strip())
    if not body_parts:
        body = message.get_body(preferencelist=("html",))
        if body is not None:
            extractor = _HTMLTextExtractor()
            extractor.feed(body.get_content())
            text = "".join(extractor.parts).strip()
            if text:
                body_parts.append(text)
    return "\n".join([*headers, *body_parts])


def _read_docx(path: Path) -> str:
    document = Document(path)
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            values = [cell.text.strip() for cell in row.cells]
            if any(values):
                parts.append(" | ".join(values))
    return "\n".join(parts)


def _read_pptx(path: Path) -> list[tuple[int, str, str | None]]:
    presentation = Presentation(path)
    slides: list[tuple[int, str, str | None]] = []
    for slide_number, slide in enumerate(presentation.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text.strip():
                parts.append(shape.text.strip())
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        parts.append(" | ".join(cells))
        slides.append((0, "\n".join(parts), f"Slide {slide_number}"))
    return slides


def _read_spreadsheet(path: Path) -> list[tuple[int, str, str | None]]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    sheets: list[tuple[int, str, str | None]] = []
    try:
        for worksheet in workbook.worksheets:
            rows: list[str] = []
            for row in worksheet.iter_rows(values_only=True):
                values = [
                    value.isoformat() if hasattr(value, "isoformat") else str(value)
                    for value in row
                    if value is not None and str(value).strip()
                ]
                if values:
                    rows.append(" | ".join(values))
            if not rows:
                continue
            text = f"Sheet: {worksheet.title}\n" + "\n".join(rows)
            sheets.append((0, text, f"Sheet: {worksheet.title}"))
    finally:
        workbook.close()
    return sheets


def _read_image(path: Path) -> str:
    with Image.open(path) as image:
        oriented_image = ImageOps.exif_transpose(image)
        return pytesseract.image_to_string(oriented_image)


def _read_file(path: Path) -> list[tuple[int, str, str | None]]:
    if path.suffix.lower() == ".pdf":
        reader = PdfReader(str(path))
        return [
            (page_number, page.extract_text() or "", None)
            for page_number, page in enumerate(reader.pages, start=1)
        ]
    extension = path.suffix.lower()
    if extension in {".md", ".markdown", ".txt"} | SOURCE_CODE_EXTENSIONS:
        return [(0, path.read_text(encoding="utf-8"), None)]
    if extension in {".vtt", ".srt"}:
        return [(0, _read_transcript(path), "Meeting transcript")]
    if extension in {".html", ".htm"}:
        extractor = _HTMLTextExtractor()
        extractor.feed(path.read_text(encoding="utf-8"))
        return [(0, "".join(extractor.parts), None)]
    if extension == ".docx":
        return [(0, _read_docx(path), None)]
    if extension == ".pptx":
        return _read_pptx(path)
    if extension in {".xlsx", ".xlsm"}:
        return _read_spreadsheet(path)
    if extension == ".eml":
        return [(0, _read_email(path), "Email")]
    if extension in IMAGE_EXTENSIONS:
        return [(0, _read_image(path), "Image OCR")]
    raise ValueError(f"Unsupported document format: {path.suffix}")


def load_chunks(docs_dir: Path = DOCS_DIR) -> tuple[set[str], list[DocumentChunk]]:
    root = docs_dir.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Document directory does not exist: {root}")

    files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        raise ValueError(
            f"No supported documents found in {root}; add supported files before ingesting."
        )

    indexed_files: set[str] = set()
    chunks: list[DocumentChunk] = []
    for path in files:
        filename = path.relative_to(root).as_posix()
        file_chunks: list[DocumentChunk] = []
        for page, page_text, location in _read_file(path):
            for chunk_index, text in enumerate(chunk_text(page_text)):
                file_chunks.append(
                    DocumentChunk(
                        text=text,
                        filename=filename,
                        page=page,
                        chunk_id=chunk_index,
                        id=_chunk_id(filename, page, chunk_index, location),
                        location=location,
                    )
                )
        if file_chunks:
            indexed_files.add(filename)
            chunks.extend(file_chunks)
        else:
            logger.warning("document_has_no_extractable_text", extra={"filename": filename})

    if not chunks:
        raise ValueError(
            "No extractable text found. Scanned PDFs need OCR conversion; "
            "images require Tesseract OCR."
        )
    return indexed_files, chunks


def ingest_documents(
    docs_dir: Path = DOCS_DIR,
    collection: Collection | None = None,
    embedder: Embedder = embed_texts,
) -> IngestResult:
    request_id = new_request_id()
    target_collection = collection or get_collection()
    indexed_files, chunks = load_chunks(docs_dir)
    desired_ids = {chunk.id for chunk in chunks}

    existing = target_collection.get(include=["metadatas"])
    existing_ids = set(existing["ids"])

    for offset in range(0, len(chunks), EMBEDDING_BATCH_SIZE):
        batch = chunks[offset : offset + EMBEDDING_BATCH_SIZE]
        vectors = embedder([chunk.text for chunk in batch], request_id)
        if len(vectors) != len(batch):
            raise ValueError("Embedding provider returned a different number of vectors than chunks.")
        target_collection.upsert(
            ids=[chunk.id for chunk in batch],
            embeddings=vectors,
            documents=[chunk.text for chunk in batch],
            metadatas=[chunk.metadata() for chunk in batch],
        )

    stale_ids = existing_ids - desired_ids
    if stale_ids:
        target_collection.delete(ids=sorted(stale_ids))

    return IngestResult(
        files_indexed=len(indexed_files),
        chunks_indexed=len(chunks),
        stale_chunks_removed=len(stale_ids),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Index supported local documents.")
    parser.add_argument("--docs-dir", type=Path, default=DOCS_DIR)
    args = parser.parse_args()

    result = ingest_documents(docs_dir=args.docs_dir)
    print(
        f"Indexed {result.chunks_indexed} chunks from {result.files_indexed} files; "
        f"removed {result.stale_chunks_removed} stale chunks."
    )


if __name__ == "__main__":
    main()
