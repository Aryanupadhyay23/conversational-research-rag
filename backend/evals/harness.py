"""Shared harness connecting DeepEval and operational evals to the system backend."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

from deepeval.models.base_model import DeepEvalBaseLLM
from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser
from langchain_core.retrievers import BaseRetriever

from backend.config import DEFAULT_LLM_MODEL, get_eval_llm, get_llm
from backend.ingestion.pipeline import ingest_documents
from backend.ingestion.retriever import build_bm25_retriever
from backend.prompts.generation import answer_generation_prompt
from backend.services.agent_service import AgentService
from backend.utils.helpers import extract_text_content

EVALS_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = EVALS_ROOT.parent.parent


@dataclass
class LocalUpload:
    """File-like wrapper compatible with ingest_documents()."""
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    def getvalue(self) -> bytes:
        return self.path.read_bytes()


def resolve_golden_path(path: str | Path) -> Path:
    """Locate a golden dataset file in backend/evals/goldens or project root."""
    p = Path(path)
    for candidate in (p, EVALS_ROOT / p, PROJECT_ROOT / p):
        if candidate.exists():
            return candidate.resolve()
    matches = list((EVALS_ROOT / "goldens").rglob(p.name))
    return matches[0] if matches else EVALS_ROOT / p


def load_goldens(path: str | Path) -> Any:
    """Load a golden JSON file."""
    return json.loads(resolve_golden_path(path).read_text(encoding="utf-8"))


class GeminiDeepEvalJudge(DeepEvalBaseLLM):
    """DeepEval LLM judge adapter using backend.config.get_eval_llm()."""

    def __init__(self, model_name: str = DEFAULT_LLM_MODEL, llm: Any = None):
        self.model_name = model_name
        self._custom_llm = llm
        super().__init__(model=model_name)

    def load_model(self):
        return self._custom_llm or get_eval_llm()

    def generate(self, prompt: str, schema: Any = None) -> Any:
        if schema:
            return self.model.with_structured_output(schema).invoke(prompt)
        res = self.model.invoke(prompt)
        return extract_text_content(getattr(res, "content", res))

    async def a_generate(self, prompt: str, schema: Any = None) -> Any:
        if schema:
            return await self.model.with_structured_output(schema).ainvoke(prompt)
        res = await self.model.ainvoke(prompt)
        return extract_text_content(getattr(res, "content", res))

    def get_model_name(self) -> str:
        return self.model_name


def get_judge_model(model_name: str = DEFAULT_LLM_MODEL) -> GeminiDeepEvalJudge:
    return GeminiDeepEvalJudge(model_name=model_name)


def _prompt_payload(query: str, context: str | Sequence[str]) -> Dict[str, Any]:
    ctx = context if isinstance(context, str) else "\n\n".join(str(c) for c in context if c)
    return {"chat_history": [], "route": "retrieve", "context": ctx, "question": query}


def generate_answer(query: str, context: str | Sequence[str], temperature: float = 0.0) -> str:
    """Generate an answer using the system prompt and LLM."""
    chain = answer_generation_prompt | get_llm(temperature=temperature) | StrOutputParser()
    return extract_text_content(chain.invoke(_prompt_payload(query, context)))


def generate_answer_stream(query: str, context: str | Sequence[str], temperature: float = 0.0) -> Iterator[str]:
    """Stream answer chunks using the system prompt and LLM."""
    chain = answer_generation_prompt | get_llm(temperature=temperature)
    for chunk in chain.stream(_prompt_payload(query, context)):
        text = extract_text_content(getattr(chunk, "content", chunk))
        if text:
            yield text


def build_default_eval_retriever() -> BaseRetriever:
    """Build an in-memory BM25 retriever over golden contexts when no PDFs are supplied."""
    docs: List[Document] = []
    for rel_path in ("goldens/pipeline/faithfulness_dataset.json", "goldens/retriever_golden_dataset.json"):
        resolved = resolve_golden_path(rel_path)
        if not resolved.exists():
            continue
        data = json.loads(resolved.read_text(encoding="utf-8"))
        records = data.get("records", []) if isinstance(data, dict) else data
        for idx, item in enumerate(records):
            ctx = item.get("ideal_context") or item.get("golden_context")
            chunks = ctx if isinstance(ctx, list) else ([ctx] if isinstance(ctx, str) and ctx.strip() else [])
            for c_idx, chunk in enumerate(chunks):
                docs.append(Document(page_content=str(chunk), metadata={"source": rel_path, "idx": f"{idx}_{c_idx}"}))

    return build_bm25_retriever(docs or [Document(page_content="No evaluation documents indexed.")])


class SystemRagPipeline:
    """Adapter wrapping AgentService + retriever with a simple .invoke(query) interface."""

    def __init__(
        self,
        retriever: Optional[BaseRetriever] = None,
        pdf_paths: Optional[Sequence[str | Path]] = None,
        use_agent_graph: bool = True,
    ):
        if retriever is not None:
            self.retriever = retriever
        elif pdf_paths:
            self.retriever, _ = ingest_documents([LocalUpload(Path(p)) for p in pdf_paths])
        else:
            self.retriever = build_default_eval_retriever()
        self.agent_service = AgentService(retriever=self.retriever) if use_agent_graph else None

    def invoke(self, query: str) -> Dict[str, Any]:
        if self.agent_service is not None:
            res = asyncio.run(self.agent_service.aexecute_query(query, session_id=f"eval_{uuid.uuid4().hex[:10]}"))
            context = [s.get("snippet", "") for s in (res.sources or []) if s.get("snippet")]
            if not context:
                context = [d.page_content for d in self.retriever.invoke(query)]
            return {"query": query, "context": context, "answer": res.answer, "sources": res.sources, "metadata": res.metadata}

        context = [doc.page_content for doc in self.retriever.invoke(query)]
        return {"query": query, "context": context, "answer": generate_answer(query, context)}


def summarize_by_metric(result: Any) -> Dict[str, Dict[str, Any]]:
    """DeepEval EvaluationResult -> {metric_name: {n, pass_rate, avg/min/max score}}."""
    test_results = getattr(result, "test_results", None) or (result if isinstance(result, list) else [])
    buckets: Dict[str, Dict[str, Any]] = {}
    for tr in test_results:
        for m in getattr(tr, "metrics_data", None) or getattr(tr, "metrics", None) or []:
            b = buckets.setdefault(getattr(m, "name", "unknown"), {"scores": [], "passed": 0, "total": 0})
            b["total"] += 1
            if (score := getattr(m, "score", None)) is not None:
                b["scores"].append(score)
            if getattr(m, "success", False):
                b["passed"] += 1

    return {
        name: {
            "n": b["total"],
            "pass_rate": (100 * b["passed"] / b["total"]) if b["total"] else 0.0,
            "avg_score": (sum(b["scores"]) / len(b["scores"])) if b["scores"] else float("nan"),
            "min_score": min(b["scores"]) if b["scores"] else float("nan"),
            "max_score": max(b["scores"]) if b["scores"] else float("nan"),
        }
        for name, b in buckets.items()
    }


def print_summary(title: str, summary: Dict[str, Dict[str, Any]]) -> None:
    print(f"\n{'=' * 60}\n{title}  (per-metric summary)\n{'=' * 60}")
    for name, s in summary.items():
        avg = f"{s['avg_score']:.2f}" if s["avg_score"] == s["avg_score"] else "nan"
        print(f"  {name:<26} pass_rate={s['pass_rate']:5.0f}%  avg={avg}  n={s['n']}")
    print("=" * 60)
