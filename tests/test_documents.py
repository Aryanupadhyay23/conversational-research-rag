import unittest
from unittest.mock import Mock, patch

from backend.graph.nodes.generation_node import _check_groundedness, format_answer_node
from backend.ingestion import pipeline
from backend.routes.documents.router import SyncUploadWrapper


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.file = SyncUploadWrapper("paper.pdf", b"test")
        self.registry = self.enterContext(patch.object(pipeline, "get_document_registry")).return_value
        self.record = {"status": pipeline.COMPLETED, "chunk_count": 1}
        self.registry.claim.return_value = (self.record, False)
        self.verify = self.enterContext(patch.object(pipeline, "verify_document_points"))

    def test_duplicate_contents_counted_once(self):
        with patch.object(pipeline, "load_document_chunks", return_value=[Mock()]), patch.object(
            pipeline, "build_hybrid_retriever"
        ):
            _, count = pipeline.ingest_documents([self.file, SyncUploadWrapper("copy.pdf", b"test")])
        self.assertEqual(count, 1)
        self.registry.claim.assert_called_once()

    def test_repair_respects_another_workers_claim(self):
        self.verify.return_value = False
        self.registry.claim.side_effect = [(self.record, False), ({"status": pipeline.PROCESSING}, False)]
        with patch.object(pipeline, "load_pdf_from_bytes") as parse:
            with self.assertRaisesRegex(RuntimeError, "already being indexed"):
                pipeline.ingest_documents([self.file])
            parse.assert_not_called()
        self.registry.fail.assert_not_called()


class GroundingTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_evidence_stays_ungraded(self):
        self.assertIsNone(await _check_groundedness("answer", "", None))
        result = await format_answer_node({"generation": "answer"})
        self.assertIsNone(result["metadata"]["groundedness"])

    async def test_grader_failure_is_not_a_positive_verdict(self):
        with patch("backend.graph.nodes.generation_node.GROUNDING_PROMPT") as prompt:
            prompt.__or__.side_effect = RuntimeError("offline")
            self.assertIsNone(await _check_groundedness("answer", "evidence", Mock()))
