"""Typed calls to the local Ollama embedding and chat APIs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from time import perf_counter

import httpx
import ollama
from ollama import ChatResponse, Client, EmbedResponse

from src.config import CHAT_MODEL, EMBEDDING_MODEL, OLLAMA_HOST
from src.observability import log_error, log_stage


class OllamaServiceError(RuntimeError):
    """Raised when a local Ollama request cannot be completed."""


_client = Client(host=OLLAMA_HOST)


def embed_texts(
    texts: Sequence[str],
    request_id: str | None = None,
) -> list[list[float]]:
    if not texts:
        return []

    operation_id = request_id or "ingest"
    started = perf_counter()
    try:
        response: EmbedResponse = _client.embed(model=EMBEDDING_MODEL, input=list(texts))
    except (ConnectionError, httpx.HTTPError, ollama.ResponseError) as error:
        log_error(request_id=operation_id, stage="embed", error=error)
        raise OllamaServiceError(
            f"Could not create embeddings with Ollama at {OLLAMA_HOST}: {error}"
        ) from error

    embeddings = response.embeddings
    if len(embeddings) != len(texts) or any(not vector for vector in embeddings):
        raise OllamaServiceError("Ollama returned an incomplete embedding response.")

    dimensions = {len(vector) for vector in embeddings}
    if len(dimensions) != 1:
        raise OllamaServiceError("Ollama returned embeddings with inconsistent dimensions.")

    log_stage(
        request_id=operation_id,
        stage="embed",
        duration_ms=(perf_counter() - started) * 1000,
        count=len(embeddings),
    )
    return [[float(value) for value in vector] for vector in embeddings]


def generate_chat(
    messages: Sequence[Mapping[str, str]],
    request_id: str,
) -> str:
    started = perf_counter()
    try:
        response: ChatResponse = _client.chat(
            model=CHAT_MODEL,
            messages=list(messages),
            options={"temperature": 0.1, "num_predict": -1},
        )
    except (ConnectionError, httpx.HTTPError, ollama.ResponseError) as error:
        log_error(request_id=request_id, stage="generate", error=error)
        raise OllamaServiceError(
            f"Could not generate an answer with Ollama at {OLLAMA_HOST}: {error}"
        ) from error

    log_stage(
        request_id=request_id,
        stage="generate",
        duration_ms=(perf_counter() - started) * 1000,
    )
    return response.message.content
