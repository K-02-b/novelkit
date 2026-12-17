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

    def test_trace_records_actual_access_in_blind_verification(self):
        session = story_tools.Session(self.index, evidence={self.key: {}})
        session.lookup("search_source", {"query": "潮汐"})
        session.lookup("search_rag", {"query": "潮汐", "scope": "future"})
        session.lookup("read_passage", {"chapter": 3, "paragraph": 1})
        self.assertEqual(
            [r["mode"] for r in session.events], ["through", "blocked", "blocked"]
        )
        self.assertEqual(session.events[0]["hits"], 1)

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

    def test_full_finds_earlier_proof_without_a_tool_request(self):
        self.chapter(1, "此前九爷也是船员。")
        proof = {"chapter": 1, "paragraph": 1, "quote": "此前九爷也是船员。"}
        client = FakeClient(
            [
                answer(self.key, "pending", basis="uncertain"),
                answer(self.key, basis="verified", citations=[proof]),
            ]
        )
        self.assertEqual(self.review_client(client)["approved"], 1)
        first, second = client.chat.completions.calls
        self.assertNotIn(proof["quote"], str(first))
        self.assertNotIn("化名", str(second))
        draft = json.loads(second["messages"][-1]["content"])["drafts"][0]
        self.assertEqual(draft["additional"][0]["text"], proof["quote"])
        trace = self.snapshot()["review_batches"][0]["trace"]
        self.assertEqual(trace["attempts"], 2)
        self.assertEqual(
            [e["tool"] for e in trace["entries"][0]["events"]],
            ["auto_context", "auto_search"],
        )

    def test_auto_fallback_looks_for_similar_phrasing_and_can_remain_uncertain(self):
        self.chapter(1, "众人都在船上。")
        client = FakeClient([answer(self.key, "pending", basis="uncertain")] * 2)
        self.assertEqual(self.review_client(client)["pending"], 1)
        trace = self.snapshot()["review_batches"][0]["trace"]
        last = trace["entries"][0]["events"][-1]
        self.assertEqual((last["tool"], last["mode"]), ("auto_rag", "lexical"))
        self.assertEqual(last["locations"], [{"chapter": 1, "paragraph": 1}])
        self.assertNotIn("化名", str(client.chat.completions.calls))

    def test_full_budget_is_shared_by_all_eight_unresolved_drafts(self):
        from novelkit import review_proof, story

        lines = [str(i) + "九爷赶路。" * 160 for i in range(100)]
        self.chapter(2, "\n".join(lines))
        items = [
            {
                **helpers.fact("九爷赶路。", chapter=2, paragraph=p),
                "id": str(p),
                "digest": story._digest(lines[p - 1]),
            }
            for p in range(10, 90, 10)
        ]
        session = story_tools.Session(self.index, evidence={r["id"]: r for r in items})
        session.remaining = story_tools.REVIEW_CHARS // 2
        base = {row["id"]: {} for row in items}
        data = review_proof.supply(session, items, base, followup=True, full=True)
        self.assertTrue(all(row["window"]["passages"] for row in data.values()))
        self.assertTrue(all(row["additional"] for row in data.values()))
        self.assertTrue(all(not row for row in base.values()))
        self.assertGreaterEqual(session.remaining, 0)

    def test_later_material_requires_a_clean_second_decision(self):
        client = FakeClient(
            [
                lookup("search_source", query="潮汐", scope="future"),
                lookup("read_passage", chapter=1, paragraph=1),
                answer(
                    self.key,
                    "correct",
                    basis="verified",
                    value="九爷的化名是潮汐。",
                    reason="未来揭示了化名",
                ),
                lookup("read_passage", chapter=3, paragraph=1),
                lookup("search_rag", query="潮汐", scope="future"),
                answer(self.key, "approve"),
            ]
        )
        self.assertEqual(self.review_client(client)["approved"], 1)
        calls = client.chat.completions.calls
        self.assertIn("潮汐是九爷的化名", str(calls[1]["messages"]))
        self.assertIn("潮汐来自西海", str(calls[3]["messages"]))
        for call in calls[3:]:
            self.assertNotIn("化名", str(call["messages"]))
        self.assertEqual(calls[-1]["messages"][-1]["content"], "[]")
        self.assertEqual(calls[-2]["messages"][-1]["content"], "[]")
        self.assertNotIn("化名", str(self.snapshot()))

    def test_failure_cannot_fall_back_to_a_future_informed_verdict(self):
        client = FakeClient(
            [
                lookup("read_passage", chapter=3, paragraph=1),
                answer(self.key, "reject", reason="后文的化名"),
            ]
        )
        self.assertEqual(self.review_client(client, mode="smart")["pending"], 1)
        self.assertNotIn("化名", str(self.snapshot()))

    def test_chapter_read_rejects_paths_and_bounds(self):
        for changes in [
            {"chapter": True},
            {"chapter": -1},
            {"paragraph": 0},
            {"chapter": "../../other"},
            {"radius": 21},
            {"file": "test"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(story_tools.Error):
                story_tools._validate(
                    "read_passage", {"chapter": 1, "paragraph": 1, **changes}
                )
        session = story_tools.Session(self.index, evidence={self.key: {}})
        session.allow_future = True
        session.remaining = 235
        rows = json.loads(
            session.lookup("read_passage", {"chapter": 3, "paragraph": 1})
        )
        self.assertEqual(rows[0]["chapter"], 3)
        self.assertTrue(session.used_future)
        self.assertGreaterEqual(session.remaining, 0)

    def test_a_verified_correction_has_two_sources_and_can_be_undone(self):
        from test_story_citations import ANCHOR, CITATION, DRAFT, JOB, LEVEL

        lines = ["路标。"] * 52 + [
            ANCHOR,
            LEVEL,
            JOB,
            "【玩家id——桦木皮】",
            "【职业：猎人】",
        ]
        self.chapter(36, "\n".join(lines))
        (key,) = self.add(DRAFT)
        client = FakeClient(
            [
                answer(key, "pending", basis="uncertain"),
                answer(
                    key,
                    "correct",
                    basis="verified",
                    value="沈心的职业是圣剑士。",
                    citations=[CITATION],
                ),
            ]
        )
        stats = story_review.run(self.work, client, "test", mode="full", ids=[key])
        self.assertEqual(stats["corrected"], 1)
        first = client.chat.completions.calls[0]["messages"][-1]["content"]
        self.assertIn(JOB, first)
        self.assertNotIn("桦木皮", first)
        second = client.chat.completions.calls[1]["messages"][-1]["content"]
        self.assertIn(JOB, second)
        self.assertNotIn("桦木皮", second)
        item = self.snapshot()["items"][key]
        self.assertEqual(item["citations"][0]["paragraph"], 55)
        self.assertEqual(item["quote"], ANCHOR)
        self.assertNotIn("转职", item["value"])
        self.chapter(37, "沈心登场。")
        later = story_tools.Session(
            story_tools.Index(self.work, 37), evidence={"D": {}}
        )
        later.lookup("get_entity", {"name": "沈心"})
        (proof,) = json.loads(later.lookup("get_evidence", {"id": key}))
        self.assertEqual(proof["citations"], [CITATION])
        self.assertEqual(later.passages[36, 55], {JOB})
        self.assertEqual(later.events[-1]["hits"], 2)
        self.assertEqual(later.events[-1]["locations"][-1]["paragraph"], 55)
        self.assertNotIn("digest", str(proof))
        self.undo(stats["batch_id"])
        old = self.snapshot()["items"][key]
        self.assertNotIn("citations", old)
        self.assertEqual(old["value"], DRAFT["value"])

    def test_verified_claim_from_player_id_alone_requires_a_field_citation(self):
        from test_story_citations import ANCHOR, CITATION, DRAFT, JOB, LEVEL

        self.chapter(36, "\n".join(["路标。"] * 52 + [ANCHOR, LEVEL, JOB]))
        (key,) = self.add(DRAFT)
        client = FakeClient(
            [
                lookup("get_context", id=key),
                answer(key, basis="verified"),
                answer(
                    key,
                    "correct",
                    basis="verified",
                    value="沈心的职业是圣剑士。",
                    citations=[CITATION],
                ),
            ]
        )
        result = story_review.run(self.work, client, "mock", mode="full", ids=[key])
        self.assertEqual(result["corrected"], 1)
        self.assertIn(JOB, client.chat.completions.calls[1]["messages"][-1]["content"])

    def test_unseen_or_fabricated_quotes_do_not_authorize_writes(self):
        for citation in [
            {"chapter": 1, "paragraph": 1, "quote": "潮汐来自西海。"},
            {"chapter": 2, "paragraph": 1, "quote": "九爷在船上。"},
            {"chapter": 3, "paragraph": 1, "quote": "潮汐是九爷的化名。"},
        ]:
            client = FakeClient([answer(self.key, citations=[citation])])
            result = story_review.run(
                self.work, client, "mock", mode="smart", force=True
            )
            self.assertEqual(result["pending"], 1)

    def test_explicit_citation_on_an_ordinary_approval(self):
        client = FakeClient(
            [
                lookup("search_source", query="潮汐", scope="past"),
                answer(
                    self.key,
                    citations=[
                        {"chapter": 1, "paragraph": 1, "quote": "潮汐来自西海。"}
                    ],
                ),
            ]
        )
        result = self.review_client(client)
        self.assertEqual(result["approved"], 1)
        self.assertEqual(
            self.snapshot()["items"][self.key]["citations"][0]["chapter"], 1
        )
        self.chapter(1, "东海。")
        self.assertTrue(self.snapshot()["items"][self.key]["stale"])
