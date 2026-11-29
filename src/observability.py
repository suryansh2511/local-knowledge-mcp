"""Small JSON logger shared by the CLI and the stdio MCP server."""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any


class JsonFormatter(logging.Formatter):
    """Keep operational logs machine-readable and send them to stderr."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("request_id", "stage", "duration_ms", "status", "count", "error"):
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging() -> None:
    level_name = os.environ.get("RAG_LOG_LEVEL", "INFO").upper()
    level = logging.getLevelNamesMapping().get(level_name)
    if not isinstance(level, int):
        raise ValueError(f"Invalid RAG_LOG_LEVEL: {level_name}")

    root_logger = logging.getLogger()
    if not any(isinstance(handler.formatter, JsonFormatter) for handler in root_logger.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        root_logger.addHandler(handler)
    root_logger.setLevel(level)


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def log_stage(
    *,
    request_id: str,
    stage: str,
    duration_ms: float,
    status: str = "ok",
    count: int | None = None,
) -> None:
    details: dict[str, str | float | int] = {
        "request_id": request_id,
        "stage": stage,
        "duration_ms": round(duration_ms, 2),
        "status": status,
    }
    if count is not None:
        details["count"] = count
    logging.getLogger("local_rag").info("stage_complete", extra=details)


def log_error(*, request_id: str, stage: str, error: Exception) -> None:
    logging.getLogger("local_rag").error(
        "stage_failed",
        extra={
            "request_id": request_id,
            "stage": stage,
            "status": "error",
            "error": str(error),
        },
    )


configure_logging()
