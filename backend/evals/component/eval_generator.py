"""
Component-level evaluation of the GENERATOR in isolation.

Feeds the system's answer_generation_prompt + LLM the GOLDEN context from the
faithfulness dataset (not the retriever output) to measure Faithfulness and
Answer Relevancy independently of retrieval.
"""

from dotenv import load_dotenv

from deepeval import evaluate
from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric
from deepeval.test_case import LLMTestCase

from backend.evals.harness import (
    generate_answer,
    get_judge_model,
    load_goldens,
    print_summary,
    summarize_by_metric,
)

load_dotenv()

GOLDEN_PATH = "goldens/pipeline/faithfulness_dataset.json"
THRESHOLD = 0.7


def run():
    goldens = load_goldens(GOLDEN_PATH)
    judge_model = get_judge_model()

    test_cases = []
    for g in goldens:
        context = g["ideal_context"]
        answer = generate_answer(g["query"], context)

        test_cases.append(
            LLMTestCase(
                input=g["query"],
                actual_output=answer,
                retrieval_context=context,
            )
        )

    metrics = [
        FaithfulnessMetric(
            threshold=THRESHOLD,
            model=judge_model,
            include_reason=True,
        ),
        AnswerRelevancyMetric(
            threshold=THRESHOLD,
            model=judge_model,
            include_reason=True,
        ),
    ]

    result = evaluate(test_cases=test_cases, metrics=metrics)
    return summarize_by_metric(result)


if __name__ == "__main__":
    print_summary("generator", run())
