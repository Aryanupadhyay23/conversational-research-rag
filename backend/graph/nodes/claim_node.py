import asyncio
import logging
import re
from langchain_core.output_parsers import StrOutputParser

from backend.schemas.state import GraphState
from backend.schemas.claim import ClaimAnalysisResult
from backend.prompts.claim import claim_analysis_prompt
from backend.tools.tools import search_arxiv_async, search_tavily_async, execute_retriever
from backend.utils.helpers import format_docs_to_context, unique_documents

logger = logging.getLogger(__name__)

async def claim_verification_node(state: GraphState) -> dict:
    """D: Claim Verification - Initiates fact-checking pipeline."""
    question = state["question"]
    logs = list(state.get("reflection_logs", []))
    logs.append(f"[Claim Verification] Initiating fact-checking pipeline for: '{question}'.")
    return {"reflection_logs": logs}

async def claim_web_search_node(state: GraphState, retriever=None) -> dict:
    """Search the active PDFs and literature once per provider."""
    question = state["question"]
    logs = list(state.get("reflection_logs", []))
    searches = {
        "arxiv": search_arxiv_async(question, max_results=4),
        "web_search": search_tavily_async(question, max_results=4, fallback=False),
    }
    if retriever is not None:
        searches["retrieve_from_vectorstore"] = execute_retriever(retriever, question)
    batches = await asyncio.gather(*searches.values(), return_exceptions=True)
    docs = []
    for name, batch in zip(searches, batches):
        if isinstance(batch, Exception):
            logger.warning("Claim search failed for %s: %s", name, batch)
            continue
        docs.extend(batch)
        logs.append(f"[Claim search] {name} returned {len(batch)} passages.")
    return {
        "documents": unique_documents(docs),
        "metadata": {**state.get("metadata", {}), "tools_used": list(searches)},
        "reflection_logs": logs,
    }


async def claim_analysis_node(state: GraphState, eval_llm) -> dict:
    """D2: Claim Analysis LLM - Evaluates claim against literature evidence."""
    claim_text = state["question"]
    docs = state.get("documents", [])
    logs = list(state.get("reflection_logs", []))
    if not docs:
        logs.append("[Claim Analysis] No evidence retrieved.")
        return {
            "claim_analysis": {
                "claim": claim_text, "verdict": "UNVERIFIED", "confidence": 0.0,
                "reasoning": "No evidence was retrieved.", "superseding_papers": [],
            },
            "reflection_logs": logs,
        }
    context_str = format_docs_to_context(docs)

    try:
        try:
            chain = claim_analysis_prompt | eval_llm.with_structured_output(ClaimAnalysisResult)
            res: ClaimAnalysisResult = await chain.ainvoke({
                "claim": claim_text,
                "context": context_str
            })
            analysis_dict = res.model_dump() if hasattr(res, "model_dump") else res.dict()
        except Exception:
            str_chain = claim_analysis_prompt | eval_llm | StrOutputParser()
            raw_text = await str_chain.ainvoke({
                "claim": claim_text,
                "context": context_str
            })
            match = re.search(
                r"^\s*(?:VERDICT:\s*)?(PARTIALLY[ _]SUPPORTED|SUPPORTED|REFUTED|UNVERIFIED)\b",
                raw_text, re.I | re.M,
            )
            verdict = match.group(1).upper().replace(" ", "_") if match else "UNVERIFIED"
            analysis_dict = {
                "claim": claim_text,
                "verdict": verdict,
                "confidence": 0.0,
                "reasoning": f"Evidence evaluated across {len(docs)} literature references.",
                "superseding_papers": []
            }
    except Exception as e:
        logger.warning(f"Claim Analysis fallback: {e}")
        analysis_dict = {
            "claim": claim_text,
            "verdict": "UNVERIFIED",
            "confidence": 0.0,
            "reasoning": "Evidence insufficient or evaluation failed; defaulting to unverified claim status.",
            "superseding_papers": []
        }

    logs.append(f"[D2: Claim Analysis LLM] Verdict: {analysis_dict.get('verdict')} (Confidence: {analysis_dict.get('confidence')}).")
    return {
        "claim_analysis": analysis_dict,
        "reflection_logs": logs
    }

async def claim_verdict_node(state: GraphState) -> dict:
    """D3: Return Verdict + Superseding Papers - Packages claim verification results."""
    analysis = state.get("claim_analysis", {})
    logs = list(state.get("reflection_logs", []))
    verdict = analysis.get("verdict", "UNVERIFIED")
    superseding = analysis.get("superseding_papers", [])

    logs.append(f"[D3: Return Verdict + Superseding Papers] Finalized verdict '{verdict}' with {len(superseding)} superseding paper(s).")
    metadata = dict(state.get("metadata", {}))
    metadata["verdict"] = verdict
    metadata["superseding_papers"] = superseding

    return {
        "metadata": metadata,
        "reflection_logs": logs
    }
