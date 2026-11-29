"""Evaluate source retrieval with hit-rate@k and mean reciprocal rank."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path, PurePosixPath
from typing import Any

from src.config import DEFAULT_TOP_K, GOLD_QA_PATH
from src.retriever import retrieve


def _normalize_source(source: str) -> str:
    return PurePosixPath(source.replace("\\", "/")).as_posix().casefold()


def calculate_metrics(
    retrieved_sources: list[list[str]],
    expected_sources: list[list[str]],
    *,
    k: int = DEFAULT_TOP_K,
) -> dict[str, float]:
    if len(retrieved_sources) != len(expected_sources):
        raise ValueError("Each retrieval ranking must have one matching gold source list.")
    if not retrieved_sources:
        raise ValueError("Cannot calculate retrieval metrics for an empty evaluation set.")
    if k < 1:
        raise ValueError("k must be at least 1.")

    hits = 0
    reciprocal_ranks: list[float] = []
    for ranking, expected in zip(retrieved_sources, expected_sources, strict=True):
        gold = {_normalize_source(source) for source in expected}
        rank = next(
            (
                index
                for index, filename in enumerate(ranking[:k], start=1)
                if _normalize_source(filename) in gold
            ),
            None,
        )
        if rank is not None:
            hits += 1
            reciprocal_ranks.append(1.0 / rank)
        else:
            reciprocal_ranks.append(0.0)

    total = len(retrieved_sources)
    return {
        f"hit_rate@{k}": hits / total,
        "mrr": sum(reciprocal_ranks) / total,
    }


def _load_gold(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"Gold Q&A file not found: {path}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"Gold Q&A file is not valid JSON: {error}") from error
    if not isinstance(data, list) or not data:
        raise ValueError(
            f"{path} has no evaluation cases. Add questions and expected_sources "
            "based on your documents (10 is a useful starter set)."
        )

    for index, item in enumerate(data):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("question"), str)
            or not item["question"].strip()
            or not isinstance(item.get("expected_sources"), list)
            or not item["expected_sources"]
            or not all(isinstance(source, str) and source for source in item["expected_sources"])
        ):
            raise ValueError(
                f"Gold case {index + 1} needs a non-empty question and "
                "a non-empty expected_sources string list."
            )
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate retrieval against a local gold set.")
    parser.add_argument("--gold", type=Path, default=GOLD_QA_PATH)
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    args = parser.parse_args()

    try:
        cases = _load_gold(args.gold)
        rankings: list[list[str]] = []
        expected: list[list[str]] = []
        for case in cases:
            results = retrieve(case["question"], top_k=args.top_k)
            rankings.append([result.filename for result in results])
            expected.append(case["expected_sources"])
    except ValueError as error:
        print(f"Evaluation cannot run: {error}", file=sys.stderr)
        return 1

    metrics = calculate_metrics(rankings, expected, k=args.top_k)
    print(
        json.dumps(
            {"evaluated_questions": len(cases), **metrics},
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
