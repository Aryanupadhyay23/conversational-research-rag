import asyncio
import logging
import re
from typing import List, Tuple
from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser

from backend.schemas.state import GraphState
from backend.schemas.relevancy import DocumentRelevanceGrade
from backend.prompts.relevancy import relevancy_prompt

logger = logging.getLogger(__name__)

async def _grade_single_doc(doc: Document, query: str, eval_llm) -> Tuple[Document, bool, str]:
    """Grade a single document chunk for relevance to the user query."""
    try:
        # Try structured output first
        chain = relevancy_prompt | eval_llm.with_structured_output(DocumentRelevanceGrade)
        res: DocumentRelevanceGrade = await asyncio.wait_for(
            chain.ainvoke({"query": query, "document": doc.page_content}),
            timeout=5.0
        )
        is_rel = res.binary_score.strip().lower() == "yes"
        return doc, is_rel, res.reasoning
    except Exception:
        # Fallback to plain text output with regex matching
        try:
            str_chain = relevancy_prompt | eval_llm | StrOutputParser()
            raw_text = await asyncio.wait_for(
                str_chain.ainvoke({"query": query, "document": doc.page_content}),
                timeout=4.0
            )
            match = re.search(r"""^\s*(?:["']?binary_score["']?\s*:\s*)?["']?(yes|no)\b""",
                              raw_text.strip().lstrip("{"), re.I | re.M)
            is_rel = bool(match and match.group(1).lower() == "yes")
            return doc, is_rel, raw_text[:80]
        except Exception as e:
            logger.debug(f"Relevancy grading fallback error: {e}")
            return doc, False, "Grading unavailable"

async def relevancy_node(state: GraphState, eval_llm) -> dict:
    """
    CRAG / Self-RAG Relevancy Check:
    Evaluates retrieved chunks using eval_llm to filter out irrelevant noise.
    If no chunks are relevant, routes to query_rewrite_node for query expansion/reformulation.
    """
    docs: List[Document] = state.get("documents", [])
    current_query = state.get("current_query", state["question"])
    logs = list(state.get("reflection_logs", []))

    if not docs:
        logs.append(f"[Relevancy Check] No documents found to evaluate for query '{current_query}'.")
        return {"documents": [], "is_relevant": False, "reflection_logs": logs}

    # Give both local and external sources a share of the grading budget.
    local, external = [], []
    for doc in docs:
        group = external if doc.metadata.get("source") in ("web", "arxiv") else local
        group.append(doc)
    candidates = local[:4] + external[:2]
    candidates.extend((local[4:] + external[2:])[:6 - len(candidates)])
    results = await asyncio.gather(*(
        _grade_single_doc(doc, current_query, eval_llm) for doc in candidates
    ))
    relevant = [doc for doc, keep, _ in results if keep]
    logs.append(f"[Relevancy Check] Kept {len(relevant)} of {len(candidates)} passages.")
    return {"documents": relevant, "is_relevant": bool(relevant), "reflection_logs": logs}
