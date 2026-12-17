"""Trace tool protocol boundaries and evidence delivered to the reviewer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path[:0] = [
    str(Path(__file__).resolve().parents[1]),
    str(Path(__file__).resolve().parent),
]
import test_story_review as helpers
from test_novelkit import FakeClient, FakeResponse
from test_story_tools import lookup

from novelkit import storage, story_review, story_tools


def answer(key, decision="approve", **changes):
    row = {
        "id": key,
        "decision": decision,
        "reason": "原文可查",
        "basis": "direct",
        "evidence": "quote",
        **changes,
    }
    return FakeResponse(json.dumps({"reviews": [row]}, ensure_ascii=False))


class ReviewTools(helpers.ReviewCase):
    def setUp(self):
        super().setUp()
        self.chapter(1, "潮汐来自西海。")
        self.chapter(2, "九爷在船上。")
        self.chapter(3, "潮汐是九爷的化名。")
        (self.key,) = self.add(helpers.fact("九爷在船上。", chapter=2))
        self.index = story_tools.Index(self.work, 2)

    def review_client(self, client, mode="full"):
        return story_review.run(self.work, client, "mock", mode=mode)

    def test_only_review_can_query_earlier_sources(self):
        args = {"query": "潮汐", "scope": "past"}
        with self.assertRaises(story_tools.Error):
            story_tools.Session(self.index).lookup("search_source", args)
        for bad in [
            {"work": "other"},
            {"scope": "unknown"},
            {"offset": True},
            {"path": "any"},
        ]:
            with self.assertRaises(story_tools.Error):
                story_tools._validate("search_source", {**args, **bad})
        client = FakeClient([lookup("search_source", **args), answer(self.key)])
        self.assertEqual(self.review_client(client)["approved"], 1)
        first, last = client.chat.completions.calls
        self.assertIn("search_source", [t["function"]["name"] for t in first["tools"]])
        reply = json.loads(last["messages"][-1]["content"])
        self.assertEqual(reply[0]["text"], "潮汐来自西海。")
        self.assertNotIn("化名", str(last["messages"]))

    def test_changed_lookup_invalidates_the_batch(self):
        session = story_tools.Session(self.index, evidence={self.key: {}})
        session.lookup("search_source", {"query": "潮汐", "scope": "past"})
        self.chapter(1, "改动。")
        with self.assertRaises(storage.Conflict):
            session.verify()

    def test_json_rag_with_unindexed_book(self):
        req = {
            "queries": [
                {"name": "search_rag", "arguments": {"query": "潮汐", "scope": "past"}}
            ]
        }
        client = FakeClient([FakeResponse(json.dumps(req)), answer(self.key)])
        client.protocol = "codex"
        self.assertEqual(self.review_client(client)["approved"], 1)
        first, last = client.chat.completions.calls
        self.assertIn("search_rag", first["messages"][0]["content"])
        self.assertIn("潮汐来自西海", last["messages"][-1]["content"])
        self.assertNotIn("化名", last["messages"][-1]["content"])
