"""Shared paths and model settings for the local RAG application."""

import os
from pathlib import Path


# Resolve from this file so all configured paths stay absolute and portable.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = (PROJECT_ROOT / "data").resolve()
DOCS_DIR = Path(os.environ.get("RAG_DOCS_DIR", DATA_DIR / "docs")).expanduser().resolve()
CHROMA_DIR = Path(
    os.environ.get("RAG_CHROMA_DIR", DATA_DIR / "chroma")
).expanduser().resolve()
EVAL_DIR = (PROJECT_ROOT / "eval").resolve()
GOLD_QA_PATH = EVAL_DIR / "gold_qa.json"

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
CHAT_MODEL = os.environ.get("RAG_CHAT_MODEL", "llama3.1:8b")
EMBEDDING_MODEL = os.environ.get("RAG_EMBEDDING_MODEL", "nomic-embed-text")

CHUNK_SIZE = int(os.environ.get("RAG_CHUNK_SIZE", "800"))
CHUNK_OVERLAP = int(os.environ.get("RAG_CHUNK_OVERLAP", "100"))
DEFAULT_TOP_K = int(os.environ.get("RAG_DEFAULT_TOP_K", "5"))
MAX_TOP_K = 20
EMBEDDING_BATCH_SIZE = 32
CHROMA_COLLECTION = os.environ.get("RAG_CHROMA_COLLECTION", "documents")
