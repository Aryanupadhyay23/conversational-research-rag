import logging
import re
from langchain_core.output_parsers import StrOutputParser

from backend.schemas.state import GraphState
from backend.schemas.router import RouterDecision
from backend.prompts.router import router_prompt

logger = logging.getLogger(__name__)

async def router_node(state: GraphState, eval_llm) -> dict:
    """Route user query to 'retrieve', 'verify_claim', or 'direct_answer' with high-performance routing."""
    question = state["question"]
    q_clean = question.strip().lower()
    logs = list(state.get("reflection_logs", []))

    # Fast-path 1: Conversational pleasantries & greetings
    greetings = ["hi", "hello", "hey", "good morning", "good evening", "how are you", "thanks", "thank you", "who are you", "help"]
    if q_clean.rstrip("!.?") in greetings:
        decision = "direct_answer"
        reason = "Conversational greeting detected."

    # Fast-path 2: Explicit claim verification intent (word boundary check to avoid substrings like 'improve' or 'disclaimer')
    elif re.search(r"\b(verify|fact[ -]?check|is it true|debunk|prove|true or false)\b", q_clean):
        decision = "verify_claim"
        reason = "Claim verification keyword detected."

    # Fast-path 3: Paper specific queries (word-boundary regex for single words to avoid 'suitable' or 'intersection')
    elif any(kw in q_clean for kw in ["this paper", "this pdf", "the pdf", "my pdf", "the uploaded", "the paper", "uploaded pdf", "in the document", "the author", "authors conclude", "loss function"]) or re.search(r"\b(section|abstract|proposed|benchmark|architecture|dataset|table)\b", q_clean):
        decision = "retrieve"
        reason = "Document/paper reference detected."

    # Fast-path 4: Explicit trivia/general knowledge queries that clearly do not pertain to research papers
    elif any(q_clean.startswith(p) for p in ["what is the capital of", "who is the president", "weather in", "tell me a joke"]):
        decision = "direct_answer"
        reason = "Direct general trivia/entertainment query."

    # LLM classification with LangChain structured output
    else:
        try:
            try:
                chain = router_prompt | eval_llm.with_structured_output(RouterDecision)
                res: RouterDecision = await chain.ainvoke({"question": question})
                decision = res.decision
                reason = res.reasoning
            except Exception:
                raw = await (router_prompt | eval_llm | StrOutputParser()).ainvoke({"question": question})
                raw_lower = raw.lower().strip()
                match = re.search(r"\b(verify_claim|retrieve|direct_answer)\b", raw_lower)
                decision = match.group(1) if match else "retrieve"
                reason = "LLM parser fallback."
        except Exception:
            decision = "retrieve"
            reason = "Classifier unavailable. Search for supporting evidence."

    logs.append(f"[Router Decision] Categorized as `{decision}`: {reason}")
    return {
        "route": decision,
        "current_query": question,
        "reflection_logs": logs
    }
