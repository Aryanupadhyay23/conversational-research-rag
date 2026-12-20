"""Exercise the actual API, graph, and checkpoints without external services."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import MemorySaver

from api import app
from backend.database.documents import DocumentRegistry
from backend.services.agent_service import AgentService


class LocalEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [1.0, 0.0, 0.0]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
            "LANGSMITH_TRACING_V2": "false", "LANGCHAIN_TRACING": "false",
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.prompts = []
        self.plans = []
        self.calls = []
        self.grades = []
        self.verdicts = []

        def answer(prompt):
            self.prompts.append(prompt.to_messages())
            return AIMessage(content="Final answer")

        def plan(prompt):
            self.plans.append(prompt.to_messages()[-1].content)
            return AIMessage(content="Internal plan", tool_calls=self.calls.pop(0) if self.calls else [])

        def structured(schema):
            def respond(prompt):
                if schema.__name__ == "QueryRewrite":
                    return schema(rewritten_query="expanded query", rationale="clarify")
                if schema.__name__ == "DocumentRelevanceGrade":
                    text = prompt.to_messages()[-1].content
                    self.grades.append(text)
                    return schema(binary_score="yes" if "evidence" in text else "no", reasoning="test")
                if schema.__name__ == "GroundednessGrade":
                    return schema(is_grounded=True, reason="test")
                if schema.__name__ == "RouterDecision":
                    return schema(decision="retrieve", reasoning="follow-up")
                if schema.__name__ == "ClaimAnalysisResult":
                    self.verdicts.append(prompt.to_messages()[-1].content)
                    return schema(claim="test", verdict="SUPPORTED", confidence=0.8, reasoning="test")
                raise AssertionError(schema)
            return RunnableLambda(respond)

        model = RunnableLambda(answer)
        model.bind_tools = lambda tools: RunnableLambda(plan)
        model.with_structured_output = structured
        with patch("backend.graph.workflow.get_llm", return_value=model), patch(
            "backend.graph.workflow.get_eval_llm", return_value=model
        ):
            self.service = AgentService(checkpointer=MemorySaver())
        self.enterContext(patch("backend.services.agent_service._service", self.service))
        self.web = self.enterContext(patch("backend.graph.nodes.agent_node.search_tavily_async", return_value=[]))
        self.enterContext(patch("backend.graph.nodes.claim_node.search_tavily_async", return_value=[]))
        self.enterContext(patch("backend.graph.nodes.claim_node.search_arxiv_async", return_value=[]))

    def ask(self, query, session="one", stream=False):
        response = self.client.post("/chat/stream" if stream else "/chat",
                                    json={"username": "alice", "session_id": session, "query": query})
        response.raise_for_status()
        if not stream:
            return response.json()
        events = [json.loads(line[6:]) for line in response.text.splitlines()
                  if line.startswith("data: ") and line != "data: [DONE]"]
        self.assertEqual(events[-1]["type"], "final", events[-1])
        self.assertEqual("".join(e["content"] for e in events if e["type"] == "token"), events[-1]["answer"])
        return events[-1]

    def test_direct_then_repeated_question_preserves_only_chat_turns(self):
        self.assertEqual(self.ask("hello!", stream=True)["route"], "direct_answer")
        self.web.assert_not_called()
        self.web.return_value = [Document(page_content="evidence")]
        query = "Help explain the paper"
        self.assertEqual(self.ask(query)["route"], "retrieve")
        self.ask(query, stream=True)
        self.assertEqual([m.content for m in self.prompts[-1][1:-1]],
                         ["hello!", "Final answer", query, "Final answer"])

    def test_rewrite_and_duplicate_tool_calls(self):
        query = "Summarize the paper"
        call = {"name": "web_search", "args": {"query": query}, "id": "dup"}
        self.calls = [[call, call]]
        self.web.side_effect = [[Document(page_content="noise")], [Document(page_content="evidence")]]
        result = self.ask(query)
        self.assertIn("noise", self.plans[0])
        self.assertEqual(self.web.await_count, 2)
        self.assertEqual(self.web.await_args.args[0], "expanded query")
        self.assertEqual(result["metadata"]["rewrite_count"], 1)
        self.assertEqual([s["snippet"] for s in result["sources"]], ["evidence"])

    def test_final_attempt_still_graded(self):
        self.calls = [[{"name": "web_search", "args": {"query": q}, "id": q}] for q in ("two", "three")]
        self.web.return_value = [Document(page_content="noise")]
        result = self.ask("Explain this paper")
        self.assertEqual(result["metadata"]["retrieval_attempts"], 2)
        self.assertEqual(len(self.grades), 2)
        self.assertEqual(result["sources"], [])
        self.assertIsNone(result["metadata"]["groundedness"])

    def test_local_results_do_not_crowd_out_web(self):
        retriever = AsyncMock()
        retriever.ainvoke.return_value = [Document(page_content=f"noise {i}") for i in range(6)]
        self.service.set_retriever(retriever, "alice:one")
        self.web.return_value = [Document(page_content="web evidence", metadata={"source": "web"})]
        result = self.ask("Explain the dataset")
        self.assertEqual([s["snippet"] for s in result["sources"]], ["web evidence"])

    def test_follow_up_tool_results_reach_grader(self):
        self.calls = [[{"name": "web_search", "args": {"query": "specific search"}, "id": "next"}]]
        self.web.side_effect = [
            [Document(page_content=f"noise {i}", metadata={"source": "web"}) for i in range(6)],
            [Document(page_content="new evidence", metadata={"source": "web"})],
        ]
        result = self.ask("Explain this paper")
        self.assertEqual([s["snippet"] for s in result["sources"]], ["new evidence"])

    def test_remote_failure_keeps_local_evidence(self):
        retriever = AsyncMock()
        retriever.ainvoke.return_value = [Document(page_content="local evidence")]
        self.service.set_retriever(retriever, "alice:one")
        self.web.side_effect = TimeoutError("offline")
        result = self.ask("Summarize the PDF", stream=True)
        self.assertEqual(result["sources"][0]["snippet"], "local evidence")
        self.web.assert_not_awaited()

    def test_pdf_upload_chat_claim_and_session_isolation(self):
        import pymupdf
        from qdrant_client import QdrantClient

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        registry = DocumentRegistry(str(Path(tmp) / "documents.db"))
        client = QdrantClient(":memory:")
        self.addCleanup(client.close)
        self.enterContext(patch("backend.ingestion.pipeline.get_document_registry", return_value=registry))
        self.enterContext(patch("backend.ingestion.retriever.get_qdrant_client", return_value=client))
        self.enterContext(patch("backend.ingestion.retriever.EMBEDDING_DIMENSION", 3))
        self.enterContext(patch("backend.ingestion.retriever.get_embeddings", return_value=LocalEmbeddings()))
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50, 50), "Local evidence for dataset Orion.")
            pdf = doc.tobytes()
        response = self.client.post("/upload", files={"files": ("study.pdf", pdf, "application/pdf")},
                                    data={"username": "alice", "session_id": "one"})
        self.assertEqual(response.status_code, 200, response.text)
        result = self.ask("What dataset does this paper use?", stream=True)
        self.assertEqual(result["sources"][0]["source_name"], "study.pdf")
        self.assertEqual(result["sources"][0]["page_number"], 1)
        self.assertEqual(self.ask("Verify the dataset")["claim_analysis"]["verdict"], "SUPPORTED")
        self.assertIn("Orion", self.verdicts[0])
        other = self.ask("Verify the dataset", session="two")
        self.assertEqual(other["claim_analysis"]["verdict"], "UNVERIFIED")
        self.assertEqual(other["sources"], [])
        self.assertEqual(len(self.verdicts), 1)
