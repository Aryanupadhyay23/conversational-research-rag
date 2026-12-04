"""Online evaluation worker: polls LangSmith traces and logs RAG triad feedback."""

import os
import time
from dotenv import load_dotenv
from langsmith import Client

from deepeval.metrics import (
    AnswerRelevancyMetric,
    ContextualRelevancyMetric,
    FaithfulnessMetric,
)
from deepeval.test_case import LLMTestCase

from backend.evals.harness import get_judge_model

load_dotenv()

PROJECT = os.getenv("LANGSMITH_PROJECT", "research-rag-assistant")
THRESHOLD = 0.7
SAMPLE_RATE = float(os.getenv("ONLINE_EVAL_SAMPLE_RATE", "1.0"))
POLL_SECONDS = int(os.getenv("ONLINE_EVAL_POLL_SECONDS", "60"))


def _sampled(run):
    """Deterministic per-run sampling: same run always decided the same way."""
    return hash(str(run.id)) % 100 < SAMPLE_RATE * 100


def _existing_keys(client, run):
    """Which feedback keys this run already has so we never re-judge a key."""
    fb = client.list_feedback(run_ids=[run.id])
    return {f.key for f in fb}


def score_recent_traces(project_name: str = PROJECT):
    """Read recent root traces, score any missing triad metric, and push LangSmith feedback."""
    client = Client()
    judge_model = get_judge_model()
    runs = client.list_runs(
        project_name=project_name,
        is_root=True,
        run_type="chain",
    )

    for run in runs:
        if not _sampled(run):
            continue

        outputs = run.outputs or {}
        answer = outputs.get("answer") or outputs.get("generation")
        context = outputs.get("context")
        if not context and outputs.get("documents"):
            context = [
                getattr(d, "page_content", str(d)) for d in outputs["documents"]
            ]
        query = (run.inputs or {}).get("query") or (run.inputs or {}).get("question", "")

        if not answer or not context:
            continue

        already = _existing_keys(client, run)
        jobs = [
            (
                "faithfulness",
                FaithfulnessMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
                dict(input=query, actual_output=answer, retrieval_context=context),
            ),
            (
                "answer_relevancy",
                AnswerRelevancyMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
                dict(input=query, actual_output=answer),
            ),
            (
                "contextual_relevancy",
                ContextualRelevancyMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
                dict(input=query, actual_output=answer, retrieval_context=context),
            ),
        ]

        for key, metric, tc_kwargs in jobs:
            if key in already:
                continue
            try:
                metric.measure(LLMTestCase(**tc_kwargs))
                client.create_feedback(
                    run_id=run.id,
                    key=key,
                    score=metric.score,
                    comment=metric.reason,
                )
            except Exception as e:
                print(f"[{key}] failed on run {run.id}: {e}")


if __name__ == "__main__":
    while True:
        score_recent_traces()
        time.sleep(POLL_SECONDS)
