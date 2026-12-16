"""Review batches with a simulated, sometimes adversarial model and real SQLite."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace

from novelkit import memory, storage, story, story_review, story_tools


def fact(quote, *, chapter=1, paragraph=1, kind="event", **kwargs):
    return {
        "chapter": chapter,
        "paragraph": paragraph,
        "subject": "九爷",
        "quote": quote,
        "value": quote.rstrip("。"),
        "kind": kind,
        **kwargs,
    }


def response(_, __, system, user, **kwargs):
    data = json.loads(user)
    assert kwargs["chapter"] == data["chapter"]
    assert "审核" in system
    return {
        "reviews": [
            {"id": row["id"], "decision": "approve", "reason": "与原句一致"}
            for row in data["drafts"]
        ]
    }


class AutoReview(Workspace):
    def add(self, *rows):
        ids = []
        story.add_drafts(self.work, rows, inserted_ids=ids)
        return ids

    def snapshot(self):
        book = story.book(self.work)
        return {
            "items": {item["id"]: item for item in book["items"]},
            "review_batches": book["review_batches"],
        }

    def human(self, action, *ids):
        story.update(
            self.work,
            {
                "action": action,
                "version": story.book(self.work)["version"],
                "ids": list(ids),
            },
        )

    def undo(self, batch_id):
        story.update(
            self.work,
            {
                "action": "undo_review",
                "version": story.book(self.work)["version"],
                "batch_id": batch_id,
            },
        )

    def review(self, mode="smart", reply=response, **kwargs):
        with patch.object(story_tools, "invoke", side_effect=reply):
            return story_review.run(
                self.work, object(), "review-model", mode=mode, **kwargs
            )

    def test_legacy_preview_read_only_manual_no_model_or_migration(self):
        self.assertEqual(story_review.plan(self.work, mode="full")["count"], 0)
        self.assertFalse((self.work / story.FILE).exists())
        (key,) = self.add(fact("九爷是船主的女儿。", kind="identity"))
        with story._database(self.work, write=True) as db:
            db.execute("DROP TABLE fact_history")
        old = (self.work / story.FILE).read_bytes()
        self.assertEqual(self.review("manual", reply=AssertionError)["count"], 0)
        estimate = story_review.plan(self.work, mode="smart")
        self.assertEqual(estimate["max_calls"], story_tools.MAX_ATTEMPTS)
        self.assertEqual(self.snapshot()["review_batches"], [])
        self.assertEqual((self.work / story.FILE).read_bytes(), old)
        result = self.review(version=estimate["version"])
        self.assertEqual(result["approved"], 1)
        item = self.snapshot()["items"][key]
        self.assertEqual(item["status"], "approved")
        self.assertEqual(item["review"]["reason"], "与原句一致")
        self.assertEqual(item["review"]["batch_id"], result["batch_id"])
        self.undo(result["batch_id"])
        snap = self.snapshot()
        self.assertTrue(snap["review_batches"][0]["undone"])
        self.assertNotIn("review", snap["items"][key])
        self.assertEqual(snap["items"][key]["status"], "pending")
        with self.assertRaises(storage.Conflict):
            self.undo(result["batch_id"])

    def test_risky_proposals_fall_back_to_human_and_force_rechecks_pending_only(self):
        rows = [
            fact("听说九爷打算离开。"),
            fact("九爷小名阿九。", kind="alias", object="阿九"),
            fact("九爷是船长。", kind="identity"),
            fact("九爷是水手。", kind="identity"),
            fact("九爷登船。", known_by=["阿九"]),
            fact("九爷回乡。", revealed=5),
            fact("九爷出航。", until=6),
            fact("九爷在甲板上打了个哈欠。"),
            fact("九爷找到了沉船。"),
        ]
        self.chapter(1, "\n".join(r["quote"] for r in rows))
        ids = self.add(*[{**row, "paragraph": n} for n, row in enumerate(rows, 1)])

        def ignore(*args, **kwargs):
            data = response(*args, **kwargs)
            for row in data["reviews"]:
                if row["id"] == ids[-2]:
                    row.update(decision="reject", reason="无长期翻译价值")
            return data

        result = self.review("full", reply=ignore)
        self.assertEqual(result["pending"], 7)
        self.assertEqual(result["approved"], 1)
        self.assertEqual(result["rejected"], 1)
        plan = story_review.plan(self.work, mode="smart")
        self.assertEqual((plan["calls"], plan["skipped"]), (0, 7))
        second = self.review(force=True)
        self.assertEqual(second["count"], 7)
        with self.assertRaises(storage.Conflict):
            self.undo(result["batch_id"])
        self.undo(second["batch_id"])
        self.undo(result["batch_id"])
        self.assertEqual(story_review.plan(self.work, mode="smart")["count"], 9)

    def test_human_actions_are_final_even_after_restore(self):
        a, b = self.add(
            fact("九爷是船主的女儿。"), fact("九爷是船主的女儿。", kind="identity")
        )
        result = self.review()
        self.human("restore", a)
        self.human("reject", a)
        self.human("restore", a)
        with self.assertRaises(storage.Conflict):
            self.undo(result["batch_id"])
        snap = self.snapshot()["items"]
        self.assertEqual(snap[b]["status"], "approved")
        self.assertNotIn("review", snap[a])
        plan = story_review.plan(self.work, mode="full", force=True)
        self.assertEqual((plan["count"], plan["protected"]), (0, 1))

    def test_equivalent_merge_creates_citation_and_undo_preserves_original(self):
        first = fact("九爷是船主的女儿。", kind="identity")
        (target,) = self.add(first)
        self.human("approve", target)
        self.chapter(2, first["quote"])
        (child,) = self.add({**first, "chapter": 2})

        def merge(*args, **kwargs):
            self.assertEqual(
                json.loads(args[3])["drafts"][0]["related"][0]["id"], target
            )
            data = response(*args, **kwargs)
            data["reviews"][0].update(decision="merge", target_id=target)
            return data

        result = self.review(reply=merge, start=2, end=2, ids=[child])
        self.assertEqual(result["merged"], 1)
        snap = self.snapshot()["items"]
        self.assertEqual(snap[child]["operation"], "merge")
        self.assertEqual(snap[child]["target_id"], target)
        self.undo(result["batch_id"])
        snap = self.snapshot()["items"]
        self.assertEqual(snap[target]["status"], "approved")
        self.assertEqual(snap[child]["operation"], "create")
        self.assertEqual(snap[child]["status"], "pending")
        self.assertFalse(self.add({**first, "chapter": 2}))

    def test_partial_progress_resumes_after_client_failure_no_secrets(self):
        quotes = [f"九爷走过了第{i}座桥。" for i in range(1, 10)]
        self.chapter(1, "\n".join(quotes))
        ids = self.add(*[fact(quote, paragraph=i) for i, quote in enumerate(quotes, 1)])

        def flaky(*args, **kwargs):
            if len(json.loads(args[3])["drafts"]) == 1:
                raise RuntimeError("sk-secret")
            return response(*args, **kwargs)

        with self.assertRaises(memory.MemoryInputError) as error:
            self.review(reply=flaky)
        self.assertNotIn("sk-secret", str(error.exception))
        self.assertEqual(self.snapshot()["review_batches"][0]["count"], 8)
        self.assertEqual(self.review(ids=ids)["approved"], 1)

    def test_invalid_replies_and_concurrent_source_change_never_apply(self):
        a, b = self.add(
            fact("九爷是船主的女儿。"), fact("九爷是船主的女儿。", kind="identity")
        )
        row = {"id": a, "decision": "approve", "reason": "原文明确"}
        for invalid in (
            None,
            [],
            [row, row],
            [row, {**row, "id": "fake"}],
            [row, {**row, "id": b, "reason": "sk-secret"}],
        ):
            with self.assertRaises(memory.MemoryInputError):
                self.review(
                    reply=lambda *_, invalid=invalid, **__: {"reviews": invalid}
                )
        self.assertFalse(self.snapshot()["review_batches"])
        plan = story_review.plan(self.work, mode="smart")

        def race(*args, **kwargs):
            data = response(*args, **kwargs)
            self.chapter(1, "原句已重写")
            return data

        with self.assertRaises(storage.Conflict):
            self.review(reply=race)
        with self.assertRaises(storage.Conflict):
            self.review(version=plan["version"])
        self.assertFalse(self.snapshot()["review_batches"])
        self.assertEqual(story_review.plan(self.work, mode="full")["protected"], 2)

    def test_no_prior_or_later_human_decision_overridden_by_inflight_request(self):
        (key,) = self.add(fact("九爷是船主的女儿。"))

        def concurrent(*args, **kwargs):
            self.human("reject", key)
            return response(*args, **kwargs)

        with self.assertRaises(storage.Conflict):
            self.review(reply=concurrent)
        self.assertEqual(self.snapshot()["items"][key]["status"], "rejected")
        self.assertFalse(self.snapshot()["review_batches"])

    def test_chapter_scopes_share_an_undo_and_do_not_send_future_candidates(self):
        first = fact("九爷是船主的女儿。")
        self.chapter(5, "九爷发现了第二封遗书。")
        next_row = fact("九爷发现了第二封遗书。", chapter=5)
        a, b = self.add(first, next_row)

        def early(*args, **kwargs):
            self.assertNotIn(next_row["quote"], args[3])
            self.assertNotIn(b, args[3])
            return response(*args, **kwargs)

        first_result = self.review(reply=early, start=1, end=1, ids=[a])
        batch = first_result["batch_id"]
        self.review(start=5, end=5, ids=[b], batch_id=batch)
        groups = self.snapshot()["review_batches"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["approved"], 2)
        self.undo(batch)
        self.assertEqual(story_review.plan(self.work, mode="full")["count"], 2)

    def test_hallucinated_merges_and_unsupported_claims_are_not_trusted(self):
        a, b = self.add(
            fact("九爷是船主的女儿。", kind="identity", value="九爷是精灵公主"),
            fact("九爷是船主的女儿。"),
        )

        def invalid(*args, **kwargs):
            data = response(*args, **kwargs)
            for item in data["reviews"]:
                if item["id"] == b:
                    item.update(decision="merge", target_id=a)
            return data

        self.assertEqual(self.review("full", reply=invalid)["pending"], 2)
        self.assertFalse(
            any(row["target_id"] for row in self.snapshot()["items"].values())
        )

    def test_auto_merge_requires_same_topic_and_verbatim_fact_even_in_full_mode(self):
        first = fact("九爷是船长。", kind="identity", topic="职业")
        self.chapter(1, first["quote"])
        (target,) = self.add(first)
        self.human("approve", target)

        def merge(*args, **kwargs):
            row = json.loads(args[3])["drafts"][0]
            if row["topic"] == "职业":
                self.assertEqual(row["related"][0]["topic"], "职业")
                self.assertEqual(row["related"][0]["id"], target)
            else:
                self.assertFalse(row["related"])
            data = response(*args, **kwargs)
            if row["operation"] != "merge":
                data["reviews"][0].update(decision="merge", target_id=target)
            return data

        cases = [
            ("九爷已卸任船长。", {}),
            ("九爷是船长候选人。", {}),
            ("九爷是船长的女儿。", {"operation": "merge", "target_id": target}),
            ("九爷是船长。", {"topic": ""}),
            ("九爷是船长。", {"topic": "过去的工作"}),
            ("九爷担任船长。", {"operation": "merge", "target_id": target}),
            ("九爷否认九爷是船长。", {"operation": "merge", "target_id": target}),
        ]
        for chapter, (quote, extra) in enumerate(cases, 2):
            self.chapter(chapter, quote)
            self.add(
                {
                    **first,
                    "chapter": chapter,
                    "quote": quote,
                    "value": quote.rstrip("。"),
                    **extra,
                }
            )
        self.assertEqual(self.review("full", reply=merge)["pending"], len(cases))
        self.assertEqual(
            self.review("smart", reply=merge, force=True)["pending"], len(cases)
        )
        self.assertEqual(self.snapshot()["items"][target]["status"], "approved")

    def test_future_state_does_not_block_early_approval_but_late_conflict_is_guarded(
        self,
    ):
        self.chapter(2, "九爷是船长。")
        earlier, later = self.add(
            fact("九爷是船主的女儿。", kind="identity"),
            fact("九爷是船长。", kind="identity", chapter=2),
        )
        self.assertEqual(self.review("full")["approved"], 1)
        rows = self.snapshot()["items"]
        self.assertEqual(rows[earlier]["status"], "approved")
        self.assertEqual(rows[later]["status"], "pending")

    def test_undo_protects_pending_human_followup_as_well_as_its_parent(self):
        (target,) = self.add(fact("九爷是船主的女儿。", kind="identity"))
        result = self.review()
        self.chapter(2, "九爷是船长。")
        child = fact(
            "九爷是船长。",
            kind="identity",
            chapter=2,
            operation="update",
            target_id=target,
        )
        story.update(
            self.work,
            {
                "action": "create",
                "version": story.book(self.work)["version"],
                "chapter_version": storage.version(self.work, 2),
                "item": child,
            },
        )
        before = story.book(self.work)
        with self.assertRaises(storage.Conflict):
            self.undo(result["batch_id"])
        self.assertEqual(story.book(self.work), before)

    def test_shortened_quote_must_not_change_role(self):
        self.add(fact("九爷是船主", kind="identity"))
        self.assertEqual(self.review()["pending"], 1)
        self.assertEqual(self.review("full", force=True)["pending"], 1)

    def test_smart_keeps_paraphrase_for_manual_full_allows_review(self):
        self.add(fact("九爷是船主的女儿。", kind="identity", value="船主之女"))
        self.assertEqual(self.review()["pending"], 1)
        self.assertEqual(self.review("full", force=True)["approved"], 1)


if __name__ == "__main__":
    unittest.main()
