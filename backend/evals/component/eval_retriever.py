"""Component-level evaluation of the system retriever (Contextual Recall & Precision)."""

from __future__ import annotations

import argparse
from typing import Any, Dict, Optional, Sequence

from deepeval import evaluate
from deepeval.metrics import ContextualPrecisionMetric, ContextualRecallMetric
from deepeval.test_case import LLMTestCase
from dotenv import load_dotenv

from backend.config import CHUNK_OVERLAP, CHUNK_SIZE, EMBEDDING_MODEL_NAME, RETRIEVER_K
from backend.evals.harness import (
    SystemRagPipeline,
    get_judge_model,
    load_goldens,
    print_summary,
    summarize_by_metric,
)

load_dotenv()

GOLDEN_PATH = "goldens/component/retriever_goldens.json"
THRESHOLD = 0.7


def _extract_records(raw_data: Any) -> list[dict]:
    if isinstance(raw_data, dict) and isinstance(raw_data.get("records"), list):
        return raw_data["records"]
    if isinstance(raw_data, list):
        return raw_data
    raise ValueError("Golden dataset must be a list of records or a dict containing 'records'.")


def run(retriever: Any, golden_path: str = GOLDEN_PATH) -> Dict[str, Dict[str, Any]]:
    """Evaluate a retriever instance against the golden dataset using DeepEval."""
    goldens = _extract_records(load_goldens(golden_path))
    judge_model = get_judge_model()

    test_cases = []
    for g in goldens:
        query = g.get("query") or g.get("question", "")
        expected = g.get("ideal_answer") or g.get("reference_answer", "")
        retrieved = retriever.invoke(query)
        retrieval_context = [doc.page_content for doc in retrieved]

        test_cases.append(
            LLMTestCase(
                input=query,
                expected_output=expected,
                retrieval_context=retrieval_context,
                actual_output="(generator not evaluated in this run)",
            )
        )

    metrics = [
        ContextualRecallMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
        ContextualPrecisionMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
    ]

    result = evaluate(
        test_cases=test_cases,
        metrics=metrics,
        hyperparameters={
            "retriever": type(retriever).__name__,
            "embedding_model": EMBEDDING_MODEL_NAME,
            "chunk_size": CHUNK_SIZE,
            "chunk_overlap": CHUNK_OVERLAP,
            "top_k": RETRIEVER_K,
            "judge_model": judge_model.get_model_name(),
            "golden_set": str(golden_path),
        },
    )
    return summarize_by_metric(result)


def run_local(
    pdf_paths: Optional[Sequence[str]] = None,
    golden_path: str = GOLDEN_PATH,
) -> Dict[str, Dict[str, Any]]:
    """Standalone convenience: build the system retriever (from PDFs or default) and run."""
    rag = SystemRagPipeline(pdf_paths=pdf_paths, use_agent_graph=False)
    return run(rag.retriever, golden_path=golden_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate the system retriever with DeepEval.")
    parser.add_argument("--dataset", default=GOLDEN_PATH, help="Path to golden dataset JSON")
    parser.add_argument("--pdfs", nargs="*", default=None, help="Optional PDF files to index and evaluate")
    args = parser.parse_args()

    print_summary("retriever", run_local(pdf_paths=args.pdfs, golden_path=args.dataset))
