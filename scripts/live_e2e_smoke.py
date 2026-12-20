"""Live smoke test for configured LLM, web search, Redis, embeddings, and Qdrant."""
import asyncio
import hashlib
import json
import sys
import uuid
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.database import get_checkpointer
from backend.database.documents import get_document_registry
from backend.ingestion.pipeline import ingest_documents_async
from backend.ingestion.retriever import configured_collection_name, get_qdrant_client
from backend.services.agent_service import AgentService
from backend.tools.tools import search_tavily_async


class Upload:
    name = "__live_e2e_smoke__.pdf"

    def __init__(self, content: bytes):
        self._content = content

    def getvalue(self):
        return self._content


def make_pdf() -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 60), "The Orion benchmark contains 42 evaluation tasks.")
        return doc.tobytes()


async def main():
    from backend.ingestion import pipeline

    content = make_pdf()
    document_hash = hashlib.sha256(content).hexdigest()
    collection = configured_collection_name()
    print("1/5 qdrant", end=" ", flush=True)
    qdrant = get_qdrant_client()
    qdrant.get_collections()
    print("ok")

    print("2/5 embedding + qdrant upload", end=" ", flush=True)
    retriever, chunks = await ingest_documents_async([Upload(content)])
    print(f"ok ({chunks} chunks)")

    print("3/5 web search", end=" ", flush=True)
    web_docs = await search_tavily_async("latest research on the Orion benchmark", max_results=1, fallback=False)
    print(f"ok ({len(web_docs)} results)")

    print("4/5 llm + redis retrieve query", end=" ", flush=True)
    service = AgentService(checkpointer=get_checkpointer())
    service.set_retriever(retriever, session_id="live-e2e")
    result = await service.aexecute_query("What benchmark and task count are stated in the uploaded paper?", session_id="live-e2e")
    if not result.answer.strip():
        raise RuntimeError("LLM returned an empty answer")
    print(json.dumps({"route": result.route, "answer": result.answer[:240], "sources": len(result.sources)}))

    print("5/5 llm streaming", end=" ", flush=True)
    events = []
    async for event in service.astream_query("What is the task count?", session_id="live-e2e-stream"):
        events.append(event)
    final = next((e for e in reversed(events) if e.get("type") == "final"), None)
    if not final or not final.get("answer", "").strip():
        raise RuntimeError(f"Streaming did not produce a final answer: {events[-3:]}")
    print(json.dumps({"answer": final["answer"][:240], "sources": len(final.get("sources") or [])}))

    # Remove the smoke document's Qdrant points and registry entry.
    from qdrant_client.models import FieldCondition, Filter, MatchValue
    qdrant.delete(collection_name=collection, points_selector=Filter(must=[FieldCondition(
        key="metadata.document_hash", match=MatchValue(value=document_hash)
    )]), wait=True)
    registry = get_document_registry()
    with registry._connection() as conn:
        conn.execute("DELETE FROM documents WHERE document_hash = ?", (document_hash,))
    print("cleanup ok")


if __name__ == "__main__":
    asyncio.run(main())
