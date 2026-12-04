"""Full evaluation suite orchestrator writing regression snapshots."""

import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timezone

from dotenv import load_dotenv

from backend.config import DEFAULT_LLM_MODEL, EMBEDDING_MODEL_NAME, RETRIEVER_K
from backend.evals.application import eval_application
from backend.evals.component import eval_generator, eval_retriever
from backend.evals.harness import SystemRagPipeline
from backend.evals.metric_registry import rule_for
from backend.evals.operational import eval_ops
from backend.evals.pipeline import eval_rag_pipeline
from backend.evals.safety import eval_safety
from backend.prompts.generation import answer_generation_prompt

load_dotenv()

BASELINE_PATH = "baselines/baseline.json"
CANDIDATE_PATH = "baselines/candidate.json"


def _flatten(namespace: str, summary: dict) -> dict:
    return {
        f"{namespace}.{metric.strip().lower().replace(' ', '_')}.{stat}": val
        for metric, stats in summary.items()
        for stat, val in stats.items()
    }


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "unknown"


def _prompt_hash() -> str:
    return hashlib.sha256(str(answer_generation_prompt).encode()).hexdigest()[:12]


def run_suite(label: str = "", quiet: bool = False, full: bool = False, pdf_paths=None, use_agent_graph: bool = True) -> dict:
    """Build one SystemRagPipeline, run all 6 eval categories, and return a snapshot dict."""
    t0 = time.perf_counter()
    rag = SystemRagPipeline(pdf_paths=pdf_paths, use_agent_graph=use_agent_graph)

    metrics = {}
    metrics.update(_flatten("retriever", eval_retriever.run(rag.retriever)))
    metrics.update(_flatten("generator", eval_generator.run()))
    metrics.update(_flatten("pipeline", eval_rag_pipeline.run(rag)))
    metrics.update(_flatten("application", eval_application.run(rag)))
    metrics.update({f"safety.{k}": v for k, v in eval_safety.run_safety(rag, verbose=not quiet).items()})
    metrics.update({f"ops.{k}": v for k, v in eval_ops.run_ops(rag, verbose=not quiet).items()})

    if not full:
        metrics = {mid: v for mid, v in metrics.items() if rule_for(mid)["kind"] != "info"}

    return {
        "metadata": {
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_sha": _git_sha(),
            "prompt_hash": _prompt_hash(),
            "model": DEFAULT_LLM_MODEL,
            "embedding_model": EMBEDDING_MODEL_NAME,
            "top_k": RETRIEVER_K,
            "label": label,
            "suite_seconds": round(time.perf_counter() - t0, 1),
            "full": full,
            "n_metrics": len(metrics),
        },
        "metrics": metrics,
    }


def write_snapshot(snapshot: dict, path: str) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=2, sort_keys=True)
    return path


def main():
    parser = argparse.ArgumentParser(description="Run the full system eval suite and write a snapshot.")
    parser.add_argument("--baseline", action="store_true", help=f"write to {BASELINE_PATH}")
    parser.add_argument("--out", default=None, help="custom output path")
    parser.add_argument("--label", default="", help="describe the change this snapshot represents")
    parser.add_argument("--quiet", action="store_true", help="suppress per-eval ops/safety chatter")
    parser.add_argument("--full", action="store_true", help="also write info metrics")
    parser.add_argument("--pdfs", nargs="*", default=None, help="optional PDF files to index")
    parser.add_argument("--direct", action="store_true", help="bypass AgentService graph")
    args = parser.parse_args()

    out = args.out or (BASELINE_PATH if args.baseline else CANDIDATE_PATH)
    snapshot = run_suite(label=args.label, quiet=args.quiet, full=args.full, pdf_paths=args.pdfs, use_agent_graph=not args.direct)
    write_snapshot(snapshot, out)
    print(f"wrote snapshot -> {out} ({snapshot['metadata']['n_metrics']} metrics in {snapshot['metadata']['suite_seconds']}s)")


if __name__ == "__main__":
    main()
