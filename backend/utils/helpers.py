import logging
from typing import List, Dict, Any, Sequence

from langchain_core.documents import Document
from langchain_core.prompts import PromptTemplate, format_document

logger = logging.getLogger(__name__)

DOC_TEMPLATE = PromptTemplate.from_template("[{title}]\n{page_content}")

def extract_text_content(content: Any) -> str:
    """Extract clean string text from str, AIMessage, dict, or list of content blocks."""
    if not content:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if "text" in item:
                    parts.append(str(item["text"]))
                elif item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
            else:
                parts.append(str(getattr(item, "text", getattr(item, "content", item))))
        return "".join(parts)
    if isinstance(content, dict):
        return str(content.get("text", content.get("content", "")))
    return str(getattr(content, "content", getattr(content, "text", str(content))))

def unique_documents(docs: List[Document]) -> List[Document]:
    """Preserve retrieval order without repeating the same passage from a source."""
    unique = {}
    for doc in docs:
        meta = doc.metadata
        source = meta.get("url") or meta.get("source_name") or meta.get("title")
        unique.setdefault((source, meta.get("page"), doc.page_content), doc)
    return list(unique.values())


def format_docs_to_context(docs: List[Document]) -> str:
    """Format Document objects into readable context blocks for LLM prompts."""
    formatted = []
    for d in docs:
        meta = d.metadata or {}
        title = meta.get("title") or meta.get("source_name") or meta.get("source") or "Document"
        d_copy = Document(page_content=d.page_content, metadata={"title": title})
        formatted.append(format_document(d_copy, DOC_TEMPLATE))
    return "\n\n---\n\n".join(formatted)

def extract_sources_metadata(docs: List[Document]) -> List[Dict[str, Any]]:
    """
    Extract citation metadata with document titles, page numbers, and snippet excerpts
    for client verification.
    """
    sources = []
    seen = set()
    for d in docs:
        meta = d.metadata or {}
        title = meta.get("title") or meta.get("source_name") or meta.get("source", "Document")
        source_name = meta.get("source_name") or meta.get("source", "")
        page_idx = meta.get("page")
        page_number = meta.get("page_number")
        if page_number is None and page_idx is not None:
            page_number = int(page_idx) + 1

        clean_text = d.page_content.strip()
        if clean_text.startswith("[Document:"):
            parts = clean_text.split("]\n", 1)
            if len(parts) > 1:
                clean_text = parts[1].strip()

        snippet = clean_text[:280].replace("\n", " ").strip()
        if len(clean_text) > 280:
            snippet += "..."

        dedup_key = (source_name or title, page_number, snippet[:60])
        if dedup_key not in seen:
            seen.add(dedup_key)
            sources.append({
                "title": title,
                "source_name": source_name or title,
                "page": page_idx,
                "page_number": page_number,
                "url": meta.get("url") or meta.get("link", ""),
                "source_type": meta.get("doc_type", meta.get("source", "doc")),
                "snippet": snippet,
                "full_text": clean_text[:300]
            })
    return sources

def filter_clean_chat_history(
    messages: Sequence[Any],
    current_question: str = "",
    max_messages: int = 20
) -> List[Any]:
    """
    Extract clean conversation history without internal orchestration messages
    (such as tool dispatching or rewrite notifications) or the current user turn.
    """
    if max_messages <= 0:
        return []
    # Only the latest human message can be the current turn. Earlier identical
    # questions are still part of the conversation.
    last_human = next((i for i in reversed(range(len(messages)))
                       if getattr(messages[i], "type", "") == "human"), None)
    clean_history = []
    for i, m in enumerate(messages):
        raw_content = getattr(m, "content", "")
        content = extract_text_content(raw_content)
        if not content:
            continue

        # Ignore internal coordinator messages
        if (
            content.startswith("Dispatching retrieval tools")
            or content.startswith("Retrieved context sufficient")
            or content.startswith("Searching again with reformulated query:")
        ):
            continue

        # Ignore messages with raw tool calls
        if getattr(m, "tool_calls", None):
            continue

        # Ignore the current turn's question so it does not get duplicated
        m_type = getattr(m, "type", "")
        if i == last_human and current_question and content.strip() == current_question.strip():
            continue

        if m_type in ("human", "ai"):
            clean_history.append(m)

    return clean_history[-max_messages:]
