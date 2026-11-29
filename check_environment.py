"""Verify the local Ollama models and embedding endpoint are ready."""

from __future__ import annotations

import json
import os
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen


CHAT_MODEL = "llama3.1:8b"
EMBED_MODEL = "nomic-embed-text"
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


def get_json(url: str, payload: dict[str, object] | None = None) -> dict[str, object]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {} if data is None else {"Content-Type": "application/json"}
    request = Request(url, data=data, headers=headers)
    with urlopen(request, timeout=120) as response:
        return json.load(response)


def main() -> int:
    if sys.version_info < (3, 11):
        print(
            f"Python 3.11+ is required; found {sys.version.split()[0]}. "
            "Create the virtual environment with python3.11.",
            file=sys.stderr,
        )
        return 1

    try:
        tags_response = get_json(f"{OLLAMA_HOST}/api/tags")
        models = tags_response.get("models", [])
        if not isinstance(models, list):
            raise ValueError("Ollama /api/tags response has no valid models list.")

        installed = {
            model.get("name")
            for model in models
            if isinstance(model, dict) and isinstance(model.get("name"), str)
        }
        # Ollama may include the implicit `:latest` tag in its model list.
        missing = [
            model
            for model in (CHAT_MODEL, EMBED_MODEL)
            if model not in installed and f"{model}:latest" not in installed
        ]
        if missing:
            print(
                "Ollama is responding, but required model(s) are missing: "
                + ", ".join(missing)
                + ". Pull them with `ollama pull <model>`.",
                file=sys.stderr,
            )
            return 1

        embed_response = get_json(
            f"{OLLAMA_HOST}/api/embed",
            {"model": EMBED_MODEL, "input": "Local RAG environment verification."},
        )
        embeddings = embed_response.get("embeddings")
        if (
            not isinstance(embeddings, list)
            or not embeddings
            or not isinstance(embeddings[0], list)
            or not embeddings[0]
            or not all(isinstance(value, (int, float)) for value in embeddings[0])
        ):
            raise ValueError("Ollama returned an invalid embedding response.")

    except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as error:
        print(
            f"Environment check failed: {error}\n"
            "Make sure Ollama is running and reachable at "
            f"{OLLAMA_HOST}.",
            file=sys.stderr,
        )
        return 1

    print(f"Python: {sys.version.split()[0]} (OK)")
    print(f"Ollama: responding at {OLLAMA_HOST} (OK)")
    print(f"Chat model: {CHAT_MODEL} (installed)")
    print(f"Embedding model: {EMBED_MODEL} (installed; {len(embeddings[0])} dimensions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
