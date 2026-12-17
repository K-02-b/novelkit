"""Audit trace privacy, pagination, atomic publication and compatibility."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import memory, review_trace, story

FIRST = "a" * 32
OTHER = "b" * 32


class ReviewTrace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_old_books_and_old_batches_remain_read_only(self):
        old = [{"id": FIRST}]
        review_trace.attach(None, old)
        self.assertFalse(review_trace.page(self.work, FIRST, "1")["entries"])
        self.assertFalse((self.work / story.FILE).exists())
        with story._database(self.work, write=True):
            pass
        before = (self.work / story.FILE).read_bytes()
        with story._database(self.work) as db:
            review_trace.attach(db, old)
        self.assertEqual(old, [{"id": FIRST}])
        self.assertEqual((self.work / story.FILE).read_bytes(), before)

    def test_record_minimizes_data_and_undo_retains_history(self):
        position = {"chapter": 36, "paragraph": 55, "text": "private"}
        events = [
            {
                "tool": "search_rag",
                "mode": "lexical",
                "hits": 1,
                "query": "private",
                "locations": [position, position, {"chapter": True, "paragraph": 1}],
            },
            {"tool": "auto_context", "mode": "private", "hits": "private"},
            {"tool": "private", "hits": 0},
            {"tool": "get_memory", "hits": 0, "locations": "private"},
        ]
        with story._database(self.work, write=True) as db:
            review_trace.record(
                db, FIRST, events, chapter=36, index=1, total=2, attempts=3
            )
            raw = db.execute("SELECT events FROM review_trace").fetchone()[0]
        self.assertNotIn("private", raw)
        self.assertEqual(
            json.loads(raw),
            [
                {
                    "tool": "search_rag",
                    "hits": 1,
                    "mode": "lexical",
                    "locations": [{"chapter": 36, "paragraph": 55}],
                },
                {"tool": "auto_context", "hits": 0, "locations": []},
                {"tool": "get_memory", "hits": 0, "locations": []},
            ],
        )
        old = [{"id": FIRST, "undone": True}, {"id": OTHER}]
        with story._database(self.work) as db:
            review_trace.attach(db, old)
        self.assertNotIn("trace", old[1])
        trace = old[0]["trace"]
        self.assertEqual(
            (trace["count"], trace["attempts"], trace["queries"]), (1, 3, 3)
        )
        self.assertIsNone(trace["before"])
        self.assertEqual(trace["entries"][0]["events"], json.loads(raw))

    def test_bad_trace_does_not_prevent_history_access(self):
        with story._database(self.work, write=True) as db:
            review_trace.record(db, FIRST, [], chapter=1, index=1, total=1, attempts=1)
            db.execute("UPDATE review_trace SET events='private'")
            history = [{"id": FIRST}]
            review_trace.attach(db, history)
        self.assertTrue(history[0]["trace"]["entries"][0]["unavailable"])
        self.assertNotIn("private", str(history))

    def test_pages_are_bound_to_book_and_batch_without_repeating_linked_indices(self):
        with story._database(self.work, write=True) as db:
            for n in range(14):
                review_trace.record(
                    db, FIRST, [], chapter=n, index=1, total=1, attempts=1
                )
            review_trace.record(
                db, OTHER, [], chapter=900, index=1, total=1, attempts=1
            )
        with (
            self.assertRaises(RuntimeError),
            story._database(self.work, write=True) as db,
        ):
            review_trace.record(
                db, FIRST, [], chapter=999, index=1, total=1, attempts=1
            )
            raise RuntimeError("rollback")
        batches = [{"id": FIRST}]
        with story._database(self.work) as db:
            review_trace.attach(db, batches)
        first = batches[0]["trace"]
        self.assertEqual(first["count"], 14)
        second = review_trace.page(self.work, FIRST, str(first["before"]))
        last = review_trace.page(self.work, FIRST, str(second["before"]))
        self.assertIsNone(last["before"])
        self.assertEqual([len(x["entries"]) for x in (first, second, last)], [2, 10, 2])
        chapters = [
            r["chapter"] for page in (first, second, last) for r in page["entries"]
        ]
        self.assertEqual(chapters, list(reversed(range(14))))
        for batch, before in [
            ("../other", "2"),
            (OTHER, "-2"),
            (FIRST, "9" * 20),
            (FIRST, "0"),
        ]:
            with self.assertRaises(memory.MemoryInputError):
                review_trace.page(self.work, batch, before)
