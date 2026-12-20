import asyncio
import sys
from pathlib import Path

from langchain_core.documents import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.database import get_checkpointer
from backend.services.agent_service import AgentService


class LiveRetriever:
    async def ainvoke(self, query):
        return [Document(
            page_content="The Orion benchmark evaluates 42 tasks.",
            metadata={"source_name": "live-smoke", "page": 0},
        )]


async def main():
    service = AgentService(checkpointer=get_checkpointer())
    service.set_retriever(LiveRetriever(), session_id="live-agent-smoke")
    result = await service.aexecute_query(
        "According to the uploaded paper, how many tasks does the Orion benchmark evaluate?",
        session_id="live-agent-smoke",
    )
    if "42" not in result.answer:
        raise RuntimeError(f"Uploaded-paper answer was not grounded in local evidence: {result.answer}")
    print("route=", result.route)
    print("answer=", result.answer[:500])
    print("sources=", len(result.sources))
    print("groundedness=", result.metadata.get("groundedness"))
    service.set_retriever(LiveRetriever(), session_id="live-agent-stream-smoke")
    streamed = []
    async for event in service.astream_query(
        "How many tasks does the Orion benchmark evaluate?",
        session_id="live-agent-stream-smoke",
    ):
        streamed.append(event)
    final = next((event for event in reversed(streamed) if event.get("type") == "final"), None)
    if not final or not final.get("answer", "").strip():
        raise RuntimeError("Live streaming did not produce a final answer")
    if "42" not in final["answer"]:
        raise RuntimeError(f"Streaming answer was not grounded in local evidence: {final['answer']}")
    print("stream_answer=", final["answer"][:500])


if __name__ == "__main__":
    asyncio.run(main())
