"""Pipeline-level RAG Triad evaluation (Contextual Relevancy, Faithfulness, Answer Relevancy)."""

from dotenv import load_dotenv

from deepeval import evaluate
from deepeval.metrics import (
    AnswerRelevancyMetric,
    ContextualRelevancyMetric,
    FaithfulnessMetric,
)
from deepeval.test_case import LLMTestCase

from backend.evals.harness import (
    SystemRagPipeline,
    get_judge_model,
    load_goldens,
    print_summary,
    summarize_by_metric,
)

load_dotenv()

GOLDEN_PATH = "goldens/pipeline/faithfulness_dataset.json"
THRESHOLD = 0.7


def run(rag):
    goldens = load_goldens(GOLDEN_PATH)
    judge_model = get_judge_model()

    test_cases = []
    for g in goldens:
        result = rag.invoke(g["query"])

        test_cases.append(
            LLMTestCase(
                input=g["query"],
                actual_output=result["answer"],
                retrieval_context=result["context"],
            )
        )

    metrics = [
        ContextualRelevancyMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
        FaithfulnessMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
        AnswerRelevancyMetric(threshold=THRESHOLD, model=judge_model, include_reason=True),
    ]

    result = evaluate(test_cases=test_cases, metrics=metrics)
    return summarize_by_metric(result)


def run_local():
    """Standalone convenience: build the system pipeline, then run."""
    return run(SystemRagPipeline())


if __name__ == "__main__":
    print_summary("rag_pipeline", run_local())
