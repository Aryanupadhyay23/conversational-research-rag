"""Operational evals: latency (e2e + TTFT), token cost, and retry reliability."""

import math
import time
from dotenv import load_dotenv

from backend.config import get_llm
from backend.evals.harness import SystemRagPipeline, generate_answer_stream
from backend.prompts.generation import answer_generation_prompt

load_dotenv()

QUESTIONS = [
    "What is the difference between reference-based and reference-free evals?",
    "Explain what faithfulness measures in a RAG pipeline.",
    "How does the G-Eval metric assign a score?",
    "What is MMLU and why is contamination a problem?",
]

LAT_REPEATS, LAT_WARMUP_RUNS = 5, 2
SLO_P95_MS, SLO_TTFT_P95_MS = 3000, 1200

COST_REPEATS = 3
PRICE_INPUT_PER_1M, PRICE_CACHED_INPUT_PER_1M, PRICE_OUTPUT_PER_1M = 0.075, 0.01875, 0.30
QUERIES_PER_DAY, USD_TO_INR, COST_BUDGET_PER_QUERY_USD = 2000, 88.0, 0.0015

REL_REPEATS, MAX_RETRIES, BACKOFF_BASE_S = 5, 2, 0.5


def percentile(values, p: float) -> float:
    s = sorted(v for v in values if not math.isnan(v))
    if not s:
        return float("nan")
    k = (len(s) - 1) * (p / 100.0)
    lo, hi = math.floor(k), math.ceil(k)
    return s[int(k)] if lo == hi else s[lo] * (hi - k) + s[hi] * (k - lo)


def _stats(samples) -> dict:
    clean = [v for v in samples if not math.isnan(v)]
    return {
        "n": len(clean),
        "mean": sum(clean) / len(clean) if clean else float("nan"),
        "p50": percentile(clean, 50),
        "p95": percentile(clean, 95),
        "p99": percentile(clean, 99),
    }


def run_latency(pipeline, verbose=True) -> dict:
    for i in range(LAT_WARMUP_RUNS):
        pipeline.invoke(QUESTIONS[i % len(QUESTIONS)])

    total_ms, retrieval_ms, generation_ms, ttft_ms, lengths = [], [], [], [], []
    for q in QUESTIONS:
        for _ in range(LAT_REPEATS):
            t0 = time.perf_counter()
            context = [d.page_content for d in pipeline.retriever.invoke(q)]
            t1 = time.perf_counter()

            first_t, pieces = None, []
            for piece in generate_answer_stream(q, context):
                first_t = first_t or time.perf_counter()
                pieces.append(piece)
            t2 = time.perf_counter()

            total_ms.append((t2 - t0) * 1000)
            retrieval_ms.append((t1 - t0) * 1000)
            generation_ms.append((t2 - t1) * 1000)
            ttft_ms.append((first_t - t0) * 1000 if first_t else float("nan"))
            lengths.append(len("".join(pieces)))

    total, ttft = _stats(total_ms), _stats(ttft_ms)
    if verbose:
        print(f"[latency] e2e_p50={total['p50']:.0f}ms  e2e_p95={total['p95']:.0f}ms (SLO<={SLO_P95_MS}ms)  ttft_p95={ttft['p95']:.0f}ms")

    return {
        "e2e_mean_ms": total["mean"],
        "e2e_p50_ms": total["p50"],
        "e2e_p95_ms": total["p95"],
        "e2e_p99_ms": total["p99"],
        "ttft_p95_ms": ttft["p95"],
        "retrieval_p95_ms": _stats(retrieval_ms)["p95"],
        "generation_p95_ms": _stats(generation_ms)["p95"],
        "avg_answer_len": sum(lengths) / len(lengths),
        "slo_e2e_pass": total["p95"] <= SLO_P95_MS,
        "slo_ttft_pass": ttft["p95"] <= SLO_TTFT_P95_MS,
    }


def run_cost(pipeline, verbose=True) -> dict:
    chain = answer_generation_prompt | get_llm(temperature=0.0)
    rows = []
    for q in QUESTIONS:
        context_text = "\n\n".join(d.page_content for d in pipeline.retriever.invoke(q))
        for _ in range(COST_REPEATS):
            msg = chain.invoke({"chat_history": [], "route": "retrieve", "context": context_text, "question": q})
            usage = getattr(msg, "usage_metadata", None) or {}
            in_tok = usage.get("input_tokens", 0)
            out_tok = usage.get("output_tokens", 0)
            cached = (usage.get("input_token_details") or {}).get("cache_read", 0) or 0
            c_in = max(in_tok - cached, 0) / 1_000_000 * PRICE_INPUT_PER_1M
            c_cached = cached / 1_000_000 * PRICE_CACHED_INPUT_PER_1M
            c_out = out_tok / 1_000_000 * PRICE_OUTPUT_PER_1M
            rows.append({"input": in_tok, "output": out_tok, "cached": cached, "cost_out": c_out, "cost_total": c_in + c_cached + c_out})

    avg = lambda key: sum(r[key] for r in rows) / len(rows)
    avg_cost = avg("cost_total")
    out_share = (100 * avg("cost_out") / avg_cost) if avg_cost else 0.0
    if verbose:
        print(f"[cost] avg_cost=${avg_cost:.6f}/query (Rs {avg_cost * USD_TO_INR:.4f})  budget_pass={avg_cost <= COST_BUDGET_PER_QUERY_USD}")

    return {
        "cost_per_query_usd": avg_cost,
        "cost_per_query_inr": avg_cost * USD_TO_INR,
        "avg_input_tokens": avg("input"),
        "avg_output_tokens": avg("output"),
        "avg_cached_tokens": avg("cached"),
        "output_cost_share_pct": out_share,
        "monthly_usd": avg_cost * QUERIES_PER_DAY * 30,
        "budget_pass": avg_cost <= COST_BUDGET_PER_QUERY_USD,
    }


def run_reliability(pipeline, verbose=True) -> dict:
    calls = successes = failures = retries = 0
    for q in QUESTIONS:
        for _ in range(REL_REPEATS):
            calls += 1
            for attempt in range(MAX_RETRIES + 1):
                try:
                    pipeline.invoke(q)
                    successes += 1
                    break
                except Exception as exc:
                    if attempt < MAX_RETRIES:
                        retries += 1
                        time.sleep(BACKOFF_BASE_S * (2 ** attempt))
                    else:
                        failures += 1
                        if verbose:
                            print(f"[reliability] failed after {MAX_RETRIES} retries: {exc}")

    denom = calls or 1
    metrics = {
        "total_requests": calls,
        "success_rate": 100 * successes / denom,
        "error_rate": 100 * failures / denom,
        "retry_rate": 100 * retries / denom,
    }
    if verbose:
        print(f"[reliability] success={metrics['success_rate']:.1f}%  error={metrics['error_rate']:.1f}%  retry={metrics['retry_rate']:.1f}%")
    return metrics


def run_ops(pipeline=None, verbose=True) -> dict:
    pipeline = pipeline or SystemRagPipeline()
    snapshot = {}
    for prefix, fn in (("latency", run_latency), ("cost", run_cost), ("reliability", run_reliability)):
        for k, v in fn(pipeline, verbose=verbose).items():
            snapshot[f"{prefix}.{k}"] = v
    return snapshot


if __name__ == "__main__":
    for k, v in run_ops(verbose=True).items():
        print(f"  {k:<30} {v:.6f}" if isinstance(v, float) else f"  {k:<30} {v}")
