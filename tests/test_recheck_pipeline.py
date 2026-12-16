"""Exercise actual observer/reviewer tool sessions and book-local invalidation."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace
from test_novelkit import FakeClient, FakeResponse
from test_story_review import fact
from test_story_tools import answer, lookup

from novelkit import llm, observer, story, story_recheck, story_review, story_tools

PROFILE = {"profile_id": "group", "profile_version": "v1", "model": "reader"}
FIRST = fact("九爷是船主的女儿。", kind="identity")
# No shared subject or terms. Only an actual tool result can connect these.
SECOND = fact("林舟收起航图。", chapter=2, subject="林舟")


def verdict(key, decision):
    return FakeResponse(
        json.dumps(
            {
                "reviews": [
                    {
                        "id": key,
                        "decision": decision,
                        "reason": "核对原文",
                        "basis": "direct" if decision == "approve" else "uncertain",
                        "evidence": "quote",
                    }
                ]
            }
        )
    )


class RecheckPipeline(Workspace):
    def plan(self, **options):
        return observer.plan(self.work, selection=PROFILE, **options)

    def human(self, action, **options):
        story.update(
            self.work,
            {
                "version": story.book(self.work)["version"],
                "action": action,
                **options,
            },
        )

    def first(self):
        self.assertEqual(observer.run(self.plan(), FakeClient([answer(FIRST)])), 1)
        return story.book(self.work)["items"][0]["id"]

    def test_preapproved_budget_rechecks_an_inflight_change_in_the_same_job(self):
        key = self.first()
        self.chapter(2, SECOND["quote"])
        self.chapter(3, "九爷正在码头等船。")

        def read(client, *, messages, **kwargs):
            last = messages[-1]
            if last["role"] == "tool":
                (row,) = json.loads(last["content"])
                self.assertEqual((row["id"], row["status"]), (key, "pending"))
                self.human("approve", ids=[key])
                return answer(SECOND)
            if SECOND["quote"] in last["content"]:
                self.assertNotIn(key, str(messages))
                return lookup(query="九爷")
            self.assertIn("九爷正在码头等船。", last["content"])
            context = messages[1]["content"]
            (row,) = json.loads(context[context.index("[") :])
            self.assertEqual((row["id"], row["status"]), (key, "approved"))
            self.assertTrue(row["current"])
            return answer()

        task = self.plan()
        story_recheck.estimate(task, 1)
        self.assertEqual(task.estimate["recheck"]["pending"], 0)
        with patch.object(llm, "call_chat", side_effect=read) as ask:
            self.assertEqual(observer.run(task, object()), 1)
        self.assertEqual(ask.call_count, 3)
        book = story.book(self.work)
        self.assertEqual(book["recheck_chapters"], [2])
        self.assertEqual([r["status"] for r in book["items"]], ["approved", "pending"])
        self.assertFalse(self.plan().pending)
        self.assertFalse(self.plan(linked=True).resume)
        # Newly queued work may consume an opt-in budget at the end of this job.
        # A model-supplied status can never turn its proposal into a decision.
        progress = (self.work / observer.PROGRESS).read_bytes()
        candidate = dict(SECOND, value="林舟已收好航图", status="approved")
        client = FakeClient([answer(candidate)])
        self.assertEqual(story_recheck.run(task, client), 1)
        (call,) = client.chat.completions.calls
        self.assertEqual(call["model"], PROFILE["model"])
        payload = json.loads(call["messages"][-1]["content"])
        self.assertEqual(payload["chapter"], 2)
        self.assertEqual(payload["previous"][0]["status"], "approved")
        self.assertNotIn("九爷正在码头等船。", str(payload))
        after = story.book(self.work)
        self.assertEqual(after["recheck_chapters"], [])
        self.assertEqual(after["items"][:2], book["items"])
        proposed = after["items"][2]
        self.assertTrue(proposed["recheck_draft"])
        self.assertEqual(proposed["status"], "pending")
        self.assertFalse(self.plan(linked=True).resume)
        self.assertEqual((self.work / observer.PROGRESS).read_bytes(), progress)

    def test_linked_review_tool_reads_survive_later_human_decisions(self):
        self.chapter(2, SECOND["quote"])
        self.chapter(3, "天色渐明。")
        ids = {}

        def review(chapter, keys):
            (key,) = keys
            ids[chapter] = key
            script = (
                [verdict(key, "pending")]
                if chapter == 1
                else [lookup(query="九爷"), verdict(key, "approve")]
            )
            client = FakeClient(script)
            story_review.run(self.work, client, "reviewer", mode="smart", ids=keys)
            if chapter == 2:
                calls = client.chat.completions.calls
                self.assertNotIn(ids[1], str(calls[0]["messages"]))
                shown = json.loads(calls[1]["messages"][-1]["content"])
                self.assertEqual(shown[0]["id"], ids[1])

        reader = FakeClient([answer(FIRST), answer(SECOND), answer()])
        self.assertEqual(
            observer.run(self.plan(linked=True), reader, after_chapter=review), 2
        )
        self.assertNotIn(ids[1], str(reader.chat.completions.calls[1]["messages"]))
        progress = self.work / observer.PROGRESS
        original = progress.read_bytes()
        before = story.book(self.work)
        self.assertEqual(before["recheck_chapters"], [])
        self.assertEqual(before["items"][0]["review"]["decision"], "pending")
        self.human("approve", ids=[ids[1]])
        after = story.book(self.work)
        self.assertEqual(after["recheck_chapters"], [2])
        self.assertEqual(after["items"][1], before["items"][1])
        self.assertEqual(progress.read_bytes(), original)
        plan = self.plan(linked=True)
        self.assertFalse(plan.pending or plan.resume)
        story_recheck.estimate(plan, 1)
        self.assertEqual(plan.estimate["recheck"]["chapters"], [2])
        client = FakeClient([answer()])
        self.assertEqual(story_recheck.run(plan, client), 0)
        self.assertEqual(len(client.chat.completions.calls), 1)
        done = story.book(self.work)
        self.assertEqual(done["recheck_chapters"], [])
        self.assertEqual(done["items"], after["items"])
        self.assertEqual(done["review_batches"], after["review_batches"])
        self.assertEqual(progress.read_bytes(), original)

    def test_review_records_tool_reads_for_legacy_json_only_completions(self):
        self.chapter(2, SECOND["quote"])
        progress = json.dumps(self.plan().pending)
        (self.work / observer.PROGRESS).write_text(progress)
        ids = []
        story.add_drafts(self.work, [FIRST, SECOND], inserted_ids=ids)
        reviewer = FakeClient([lookup(query="九爷"), verdict(ids[1], "approve")])
        result = story_review.run(
            self.work, reviewer, "reviewer", mode="smart", ids=ids[1:]
        )
        self.assertEqual(result["approved"], 1)
        self.human("approve", ids=ids[:1])
        self.assertEqual(story.book(self.work)["recheck_chapters"], [2])
        self.assertFalse(self.plan().pending)
        self.assertEqual((self.work / observer.PROGRESS).read_text(), progress)

    def test_undo_invalidates_a_completed_zero_draft_chapter(self):
        key = self.first()
        result = story_review.run(
            self.work,
            FakeClient([verdict(key, "approve")]),
            "reviewer",
            mode="smart",
            ids=[key],
        )
        self.assertEqual(result["approved"], 1)
        self.chapter(2, SECOND["quote"])
        self.chapter(3, "天色渐明。")
        self.assertEqual(
            observer.run(
                self.plan(), FakeClient([lookup(query="九爷"), answer(), answer()])
            ),
            0,
        )
        self.assertEqual(story.book(self.work)["recheck_chapters"], [])
        self.human("undo_review", batch_id=result["batch_id"])
        book = story.book(self.work)
        self.assertEqual(book["recheck_chapters"], [2])
        self.assertEqual(book["items"][0]["status"], "pending")
        self.assertFalse(self.plan().pending)

    def test_resumed_chunk_restores_its_tool_dependency(self):
        key = self.first()
        self.chapter(2, SECOND["quote"] + "雾" * observer.MAX_CHARS)
        with self.assertRaisesRegex(RuntimeError, "offline"):
            observer.run(
                self.plan(),
                FakeClient(
                    [lookup(query="九爷"), answer(SECOND), RuntimeError("offline")]
                ),
            )
        task = self.plan()
        self.assertEqual(task.estimate["cached_calls"], 1)
        client = FakeClient([answer()])
        self.assertEqual(observer.run(task, client), 1)
        self.assertEqual(len(client.chat.completions.calls), 1)
        self.assertNotIn(key, str(client.chat.completions.calls))
        self.assertEqual(story.book(self.work)["recheck_chapters"], [])
        self.human("approve", ids=[key])
        self.assertEqual(story.book(self.work)["recheck_chapters"], [2])

    def test_recheck_cannot_expand_private_knowledge_or_drop_unsent_evidence(self):
        self.human("settings", viewpoint="林舟")
        rows = [
            dict(
                FIRST, known_by=["林舟"], topic=topic, value="九爷" + "甲" * 200 + topic
            )
            for topic in ("身世", "来历")
        ]
        keys = []
        story.add_drafts(self.work, rows, inserted_ids=keys)
        self.chapter(2, "九爷向林舟讲述了身世和来历。")
        observer.run(self.plan(start=2), FakeClient([answer()]))
        self.human("approve", ids=keys)
        task = self.plan(start=2)
        story_recheck.estimate(task, 1)
        draft = fact("九爷向林舟讲述了身世和来历。", chapter=2)
        client = FakeClient([answer(draft)])
        with patch.object(story_tools, "MAX_CHARS", 600):
            self.assertEqual(story_recheck.run(task, client), 1)
        data = json.loads(client.chat.completions.calls[0]["messages"][-1]["content"])
        self.assertEqual(len(data["previous"]), 1)
        book = story.book(self.work)
        self.assertEqual(book["items"][-1]["known_by"], ["林舟"])
        self.assertEqual(book["recheck_chapters"], [2])
        retry = self.plan(start=2)
        story_recheck.estimate(retry, 1)
        client = FakeClient([answer()])
        self.assertEqual(story_recheck.run(retry, client), 0)
        later = json.loads(client.chat.completions.calls[0]["messages"][-1]["content"])
        self.assertEqual(
            {i["id"] for i in data["previous"] + later["previous"]}, set(keys)
        )
        self.assertEqual(story.book(self.work)["recheck_chapters"], [])

    def test_inflight_recheck_cannot_consume_a_later_withdrawal(self):
        key = self.first()
        self.chapter(2, SECOND["quote"])
        observer.run(self.plan(), FakeClient([lookup(query="九爷"), answer()]))
        self.human("approve", ids=[key])
        task = self.plan()
        story_recheck.estimate(task, 2)

        def withdraw(client, *, messages, **kwargs):
            self.assertIn(FIRST["quote"], messages[-1]["content"])
            self.human("reject", ids=[key])
            return answer(SECOND)

        with patch.object(llm, "call_chat", side_effect=withdraw) as ask:
            self.assertEqual(story_recheck.run(task, object()), 0)
        self.assertEqual(ask.call_count, 1)
        book = story.book(self.work)
        self.assertEqual(book["recheck_chapters"], [2])
        self.assertEqual([item["status"] for item in book["items"]], ["rejected"])
        retry = self.plan()
        story_recheck.estimate(retry, 1)
        client = FakeClient([answer()])
        self.assertEqual(story_recheck.run(retry, client), 0)
        (call,) = client.chat.completions.calls
        data = json.loads(call["messages"][-1]["content"])
        self.assertEqual(data["previous"], [])
        self.assertNotIn(FIRST["quote"], str(data))
        self.assertIn(SECOND["quote"], data["passages"].values())
        self.assertEqual(story.book(self.work)["recheck_chapters"], [])
