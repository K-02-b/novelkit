"""Human changes during an authorized review, with real SQLite history."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_story_review import ReviewCase, fact, response
from test_story_tools import FakeClient, FakeResponse, lookup

from novelkit import memory, storage, story, story_review

FIRST = "九爷是船主的女儿。"


class ConcurrentReview(ReviewCase):
    def test_last_draft_handled_while_waiting_bad_reply_and_next_chapter(self):
        lines = [f"九爷走过第{i}座桥。" for i in range(1, 10)]
        self.chapter(1, "\n".join(lines))
        self.chapter(2, "九爷推门。\n九爷登船。")
        keys = self.add(*(fact(q, paragraph=i) for i, q in enumerate(lines, 1)))
        later, last = self.add(
            fact("九爷推门。", chapter=2), fact("九爷登船。", chapter=2, paragraph=2)
        )
        requests = []

        def race(*args, **kwargs):
            drafts = json.loads(args[3])["drafts"]
            requests.append([row["id"] for row in drafts])
            if len(requests) == 2:
                self.human("approve", keys[-1], later)
                return {"not": "reviews"}
            return response(*args, **kwargs)

        estimate = story_review.plan(self.work, mode="full")
        result = self.review("full", reply=race, version=estimate["version"])
        self.assertEqual(requests, [keys[:8], keys[8:], [last]])
        self.assertEqual((result["approved"], result["human_skipped"]), (9, 2))
        self.assertEqual(self.snapshot()["review_batches"][0]["count"], 9)
        self.undo(result["batch_id"])
        rows = self.snapshot()["items"]
        for key in (later, keys[-1]):
            self.assertEqual(rows[key]["status"], "approved")
            self.assertNotIn("review", rows[key])
        self.assertEqual(rows[last]["status"], "pending")

    def test_mixed_edit_reject_and_restore_take_precedence_even_when_still_pending(
        self,
    ):
        lines = ["九爷登船。", "九爷出航。", "九爷回乡。", "九爷回家。"]
        self.chapter(1, "\n".join(lines))
        edited, ignored, restored, good = self.add(
            *(fact(q, paragraph=i) for i, q in enumerate(lines, 1))
        )

        def race(*args, **kwargs):
            story.update(
                self.work,
                {
                    "version": story.book(self.work)["version"],
                    "action": "edit",
                    "id": edited,
                    "changes": {"value": "手动修改"},
                    "chapter_version": storage.version(self.work, 1),
                },
            )
            self.human("reject", ignored, restored)
            self.human("restore", restored)
            answer = response(*args, **kwargs)
            answer["reviews"].pop(0)
            answer["reviews"][0]["decision"] = "invalid"
            return answer

        result = self.review("full", reply=race)
        self.assertEqual((result["count"], result["human_skipped"]), (1, 3))
        items = self.snapshot()["items"]
        self.assertEqual(items[edited]["value"], "手动修改")
        self.assertEqual(items[ignored]["status"], "rejected")
        self.assertEqual(items[restored]["status"], "pending")
        self.assertEqual(items[good]["status"], "approved")
        for key in (edited, ignored, restored):
            self.assertNotIn("review", items[key])
        self.assertEqual(
            self.review("full", force=True, reply=AssertionError)["count"], 0
        )

    def test_unrelated_manual_changes_never_expand_the_authorized_scope(self):
        key, other = self.add(fact(FIRST), fact(FIRST, kind="identity"))

        def race(*args, **kwargs):
            self.human("approve", other)
            return response(*args, **kwargs)

        result = self.review("full", ids=[key], reply=race)
        self.assertEqual((result["approved"], result["human_skipped"]), (1, 0))
        self.assertNotIn("review", self.snapshot()["items"][other])

    def test_forged_extra_verdict_cannot_hide_behind_manual_changes(self):
        key, other = self.add(fact(FIRST), fact(FIRST, kind="identity"))

        def race(*args, **kwargs):
            self.human("approve", other)
            reply = response(*args, **kwargs)
            reply["reviews"].append(
                {"id": other, "decision": "reject", "reason": "忽略"}
            )
            return reply

        with self.assertRaises(memory.MemoryInputError):
            self.review(ids=[key], reply=race)
        self.assertEqual(self.snapshot()["items"][key]["status"], "pending")

    def test_manual_during_supplemental_request_preserves_first_pass(self):
        good, pending = self.add(fact(FIRST), fact(FIRST, kind="identity"))

        def race(*args, **kwargs):
            if "question" in args[3]:
                self.human("reject", pending)
                raise ValueError("sensitive")
            reply = response(*args, **kwargs)
            for v in reply["reviews"]:
                if v["id"] == pending:
                    v["decision"] = "pending"
            return reply

        result = self.review("full", reply=race)
        self.assertEqual((result["approved"], result["human_skipped"]), (1, 1))
        self.assertEqual(self.snapshot()["items"][good]["status"], "approved")
        self.assertEqual(self.snapshot()["items"][pending]["status"], "rejected")

    def related(self):
        self.chapter(2, "九爷是船长。\n九爷登船。")
        return self.add(
            fact(FIRST, kind="identity"),
            fact("九爷是船长。", chapter=2, kind="identity"),
            fact("九爷登船。", chapter=2, paragraph=2),
        )

    def test_changed_candidate_refreshes_only_dependent_draft(self):
        base, child, other = self.related()
        requests = []

        def race(*args, **kwargs):
            drafts = json.loads(args[3])["drafts"]
            requests.append(drafts)
            answer = response(*args, **kwargs)
            if len(requests) == 1:
                self.human("approve", base)
            else:
                answer["reviews"][0].update(
                    decision="update",
                    target_id=base,
                    basis="verified",
                    evidence="quote",
                )
            return answer

        result = self.review("full", start=2, reply=race)
        self.assertEqual(
            [[r["id"] for r in rows] for rows in requests], [[child, other], [child]]
        )
        self.assertEqual(requests[1][0]["related"][0]["id"], base)
        self.assertEqual((result["updated"], result["approved"]), (1, 1))
        self.assertEqual(self.snapshot()["items"][child]["target_id"], base)

    def test_tool_dependency_changed_restarts_without_old_transcript(self):
        (base,) = self.add(fact(FIRST, kind="identity"))
        self.chapter(2, "阿九登船。")
        (child,) = self.add(fact("阿九登船。", subject="阿九", chapter=2))

        def answer(decision):
            return FakeResponse(
                json.dumps(
                    {
                        "reviews": [
                            {"id": child, "decision": decision, "reason": "核实别名"}
                        ]
                    }
                )
            )

        client = FakeClient(
            [lookup("search_memory", query="九爷"), answer("approve"), answer("reject")]
        )
        completions = client.chat.completions
        create = completions.create

        def race(**kwargs):
            result = create(**kwargs)
            if len(completions.calls) == 2:
                self.human("reject", base)
            return result

        with patch.object(completions, "create", side_effect=race):
            result = story_review.run(
                self.work, client, "model", mode="smart", ids=[child]
            )
        self.assertEqual(result["rejected"], 1)
        first, tools, refreshed = completions.calls
        self.assertNotIn(base, str(first))
        self.assertIn(base, str(tools))
        self.assertNotIn(base, str(refreshed))

    def test_budget_exhaustion_keeps_conflict_pending_only(self):
        base, child, other = self.related()

        def race(*args, **kwargs):
            self.human("approve", base)
            kwargs["session"].attempts = story_review.MAX_CALLS
            return response(*args, **kwargs)

        result = self.review("full", start=2, reply=race)
        self.assertEqual((result["approved"], result["pending"]), (1, 1))
        items = self.snapshot()["items"]
        self.assertIn("相关记忆", items[child]["review"]["reason"])
        self.assertEqual(items[other]["status"], "approved")

    def test_second_race_cannot_trigger_unbounded_refresh(self):
        base, child, _ = self.related()
        requests = []

        def race(*args, **kwargs):
            requests.append(kwargs["session"].attempts)
            if len(requests) == 1:
                kwargs["session"].attempts = story_review.MAX_CALLS - 1
                self.human("approve", base)
            else:
                self.human("restore", base)
            return response(*args, **kwargs)

        result = self.review("full", start=2, reply=race)
        self.assertEqual(requests, [0, story_review.MAX_CALLS - 1])
        self.assertEqual((result["approved"], result["pending"]), (1, 1))
        self.assertEqual(self.snapshot()["items"][child]["status"], "pending")

    def test_source_and_db_replacement_still_stop_the_job(self):
        (key,) = self.add(fact(FIRST))

        def replace_db(*args, **kwargs):
            path = self.work / story.FILE
            copy = path.with_suffix(".new")
            copy.write_bytes(path.read_bytes())
            copy.replace(path)
            return response(*args, **kwargs)

        def rewrite(*args, **kwargs):
            self.human("approve", key)
            self.chapter(1, FIRST + "\n改写后文。")
            return response(*args, **kwargs)

        for race in (replace_db, rewrite):
            with self.assertRaises(storage.Conflict):
                self.review(reply=race)
        self.assertFalse(self.snapshot()["review_batches"])

    def test_mixed_nonhuman_and_human_changes_still_stop_the_job(self):
        key, other = self.add(fact(FIRST), fact(FIRST, kind="identity"))

        def race(*args, **kwargs):
            self.human("approve", other)
            self.add(fact(FIRST, kind="setting"))
            return response(*args, **kwargs)

        with self.assertRaises(storage.Conflict):
            self.review(ids=[key], reply=race)
        self.assertEqual(self.snapshot()["items"][key]["status"], "pending")

    def test_undo_of_active_job_is_a_hard_stop(self):
        base, child, _ = self.related()
        result = self.review(ids=[base])
        batch_id = result["batch_id"]

        def undo(*args, **kwargs):
            self.undo(batch_id)
            return response(*args, **kwargs)

        with self.assertRaises(storage.Conflict):
            self.review(batch_id=batch_id, ids=[child], reply=undo)
        with self.assertRaises(storage.Conflict):
            self.review(batch_id=batch_id, ids=[child], reply=AssertionError)
        self.assertTrue(self.snapshot()["review_batches"][0]["undone"])
        self.assertEqual(self.snapshot()["items"][child]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
