import asyncio
import logging

from backend.schemas.state import GraphState
from backend.prompts.agent import agent_prompt
from backend.tools.tools import search_tavily_async, execute_retriever
from backend.config import MAX_CHAT_HISTORY_MESSAGES, MAX_RETRIEVAL_ATTEMPTS
from backend.graph.nodes.rewrite_node import rewrite_query_with_context

from backend.utils.helpers import filter_clean_chat_history, format_docs_to_context, unique_documents

logger = logging.getLogger(__name__)

async def agent_node(state: GraphState, agent_llm, retriever, eval_llm=None) -> dict:
    """Agent evaluates current query and context to dispatch tools or conclude."""
    current_query = state.get("current_query", state["question"])
    messages = list(state.get("messages", []))
    logs = list(state.get("reflection_logs", []))
    retrieval_attempts = state.get("retrieval_attempts", 0)
    needs_retrieval = state.get("needs_retrieval", False)

    # Filter conversation history cleanly without orchestration messages
    history = filter_clean_chat_history(messages, current_question=state.get("question", ""), max_messages=MAX_CHAT_HISTORY_MESSAGES)

    # On first retrieval pass: Use LLM to contextualize & reformulate query using chat history
    if retrieval_attempts == 0 and not needs_retrieval and history and eval_llm:
        rewritten_q, rationale = await rewrite_query_with_context(current_query, history, eval_llm)
        if rewritten_q and rewritten_q.strip():
            logs.append(
                f"[Agent LLM Rewriter] Reformulated query using chat history: '{current_query}' -> '{rewritten_q}' ({rationale})."
            )
            current_query = rewritten_q

    completed = state.get("completed_tools", [])
    completed_names = {item.get("name") for item in completed}
    # Uploaded-paper evidence gets the first chance to answer. Search the web
    # only after the local retriever has been tried and the relevancy loop asks
    # for more evidence.
    if retriever is not None and "retrieve_from_vectorstore" not in completed_names:
        available = ["retrieve_from_vectorstore"]
    elif needs_retrieval or "web_search" not in completed_names:
        available = ["web_search"]
    else:
        available = []

    calls = []
    if retrieval_attempts < MAX_RETRIEVAL_ATTEMPTS:
        if retrieval_attempts == 0 or needs_retrieval:
            calls = [{"name": name, "args": {"query": current_query}} for name in available]
        else:
            try:
                prompt_input = await agent_prompt.ainvoke({
                    "history": history,
                    "query": current_query,
                    "searches": completed,
                    "context": format_docs_to_context(state.get("documents", []))[:16000],
                })
                response = await agent_llm.ainvoke(prompt_input)
                calls = getattr(response, "tool_calls", [])
            except Exception:
                logger.warning("Tool planning failed. Grading available passages.", exc_info=True)

    # Keep planning and tool results outside the checkpointed chat conversation.
    pending = []
    seen = {(item["name"], item["query"].casefold()) for item in completed}
    for call in calls:
        name = call.get("name")
        query = (call.get("args") or {}).get("query")
        if name not in available or not isinstance(query, str) or not query.strip():
            continue
        key = (name, query.strip().casefold())
        if key not in seen:
            pending.append({"name": name, "query": query.strip()})
            seen.add(key)

    logs.append(f"[Agent Node] Tool calls: {[item['name'] for item in pending]}")
    return {
        "current_query": current_query,
        "needs_retrieval": False,
        "pending_tools": pending,
        "reflection_logs": logs,
    }


async def execute_tools_node(state: GraphState, retriever) -> dict:
    """Search concurrently and merge distinct passages from this turn."""
    calls = state["pending_tools"]
    logs = list(state.get("reflection_logs", []))
    metadata = dict(state.get("metadata", {}))
    completed = state.get("completed_tools", []) + calls

    async def search(call):
        if call["name"] == "retrieve_from_vectorstore":
            return await execute_retriever(retriever, call["query"])
        return await search_tavily_async(call["query"], max_results=4)

    batches = await asyncio.gather(*(search(call) for call in calls), return_exceptions=True)
    docs = []
    for call, batch in zip(calls, batches):
        if isinstance(batch, Exception):
            logger.warning("Search failed for %s: %s", call["name"], batch)
            logs.append(f"[Search] {call['name']} unavailable.")
            continue
        logs.append(f"[Search] {call['name']} returned {len(batch)} passages.")
        docs.extend(batch)

    # Give new results a chance to enter the bounded grading window.
    docs.extend(state.get("documents", []))
    metadata["tools_used"] = list(dict.fromkeys(call["name"] for call in completed))
    return {
        "pending_tools": [],
        "completed_tools": completed,
        "documents": unique_documents(docs),
        "retrieval_attempts": state.get("retrieval_attempts", 0) + 1,
        "metadata": metadata,
        "reflection_logs": logs,
    }
