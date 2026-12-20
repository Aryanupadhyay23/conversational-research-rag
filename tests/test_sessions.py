import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from api import app
from backend.database import redis
from backend.services.agent_service import AgentService, QueryResult
from frontend import api_client


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.object(redis, "get_async_redis_client", return_value=None))
        self.enterContext(patch.object(redis, "_IN_MEMORY_USER_SESSIONS", {}))
        with patch.object(AgentService, "_compile"):
            self.service = AgentService(checkpointer=MemorySaver())
        self.enterContext(patch("backend.services.agent_service._service", self.service))

    def test_clear_only_scoped_thread(self):
        delete = self.service.checkpointer.adelete_thread = AsyncMock()
        self.client.post("/session/bob:one/clear?username=alice").raise_for_status()
        delete.assert_awaited_once_with("alice:bob:one")

    def test_delete_prefixed_session(self):
        delete = self.service.checkpointer.adelete_thread = AsyncMock()
        url = "/user/alice/sessions"
        self.client.post(url, json={"sessions": {"one": {}, "two": {}}}).raise_for_status()
        self.client.delete("/user/alice/session/alice:one").raise_for_status()
        delete.assert_awaited_once_with("alice:one")
        self.assertEqual(self.client.get(url).json()["sessions"], {"two": {}})

    def test_bad_payload_does_not_erase_sessions(self):
        url = "/user/alice/sessions"
        self.client.post(url, json={"one": {}}).raise_for_status()
        for payload in ([], {"sessions": []}, {"one": "invalid"}):
            self.assertEqual(self.client.post(url, json=payload).status_code, 422)
        self.assertEqual(self.client.get(url).json()["sessions"], {"one": {}})

    def test_chat_form_and_json_agree(self):
        run = self.service.aexecute_query = AsyncMock(return_value=QueryResult("ok"))
        for mode in ("json", "data"):
            fields = {"username": "Alice", "session_id": "  ", "query": " hello "}
            self.client.post("/chat", **{mode: fields}).raise_for_status()
            run.assert_awaited_with("hello", session_id="alice:default_session")
            fields["query"] = "  "
            self.assertEqual(self.client.post("/chat", **{mode: fields}).status_code, 422)

    def test_failed_load_is_distinct_from_empty_history(self):
        with patch.object(api_client.requests, "get") as get:
            get.return_value.status_code = 503
            self.assertIsNone(api_client.fetch_user_sessions("alice"))
            get.return_value.status_code = 200
            get.return_value.json.return_value = {"sessions": {}}
            self.assertEqual(api_client.fetch_user_sessions("alice"), {})

    def test_stream_uses_completed_run(self):
        async def events(*args, **kwargs):
            yield {"event": "on_chain_start", "name": "graph"}
            yield {"event": "on_chain_end", "parent_ids": [], "data": {"output": {"generation": "verified"}}}

        self.service.graph = AsyncMock()
        self.service.graph.astream_events = events
        response = self.client.post("/chat/stream", json={"query": "question"})
        self.assertIn('"answer": "verified"', response.text)
        self.service.graph.aget_state.assert_not_awaited()
