"""Run history is additive to the legacy plans, checkpoints and edit history."""

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_continuity import response
from test_novelkit import FakeClient
from test_planning_agent import SELECTION
from test_planning_review import ReviewWorkspace, benign, term, votes

from novelkit import planning, planning_review, storage
from webpanel.services import planning as service


class History(ReviewWorkspace):
    def history(self, kind="character", **options):
        return service.request(
            self.work, {"action": "review-history", "kind": kind, **options}
        )

    def undo(self, run_id, kind="character", **options):
        return service.request(
            self.work,
            {
                "action": "review-undo",
                "kind": kind,
                "run_id": run_id,
                "version": self.book()["version"],
                **options,
            },
        )

    def task(self, ids, mode="smart", resume=None, model="reader", kind="character"):
        return planning_review.plan(
            self.work,
            kind=kind,
            mode=mode,
            ids=ids,
            plan_version=self.book()["version"],
            selection={**SELECTION, "model": model},
            resume=resume,
        )

    def test_legacy_read_is_non_mutating_manual_batch_undo_keeps_legacy_verdict(self):
        path = self.work / planning.FILE
        self.assertEqual(self.history()["runs"], [])
        self.assertFalse(path.exists())
        ids = self.seed(
            "character",
            benign(),
            benign(attribute="其他"),
            reviews=[
                {"decision": "pending", "reason": "仍需考证"},
                {"decision": "approve", "reason": "此前已确认"},
            ],
        )
        old = self.book()
        saved = path.read_bytes()
        self.assertEqual(self.history()["total"], 0)
        self.assertEqual(saved, path.read_bytes())
        self.batch(ids[:1])
        (run,) = self.history()["runs"]
        self.assertEqual(run["mode"], "manual")
        self.assertEqual(self.history("term")["runs"], [])
        with self.assertRaises(storage.Conflict):
            self.undo(run["id"], "term")
        with self.assertRaises(storage.Conflict):
            self.undo(run["id"], version=old["version"])
        restored = self.undo(run["id"])["items"]
        self.assertEqual(restored[1], old["items"][1])
        self.assertEqual({**restored[0], "history": []}, old["items"][0])
        self.assertEqual(restored[0]["history"][0]["status"], "approved")
        self.assertTrue(self.history()["runs"][0]["undone"])
        with self.assertRaises(storage.Conflict):
            self.undo(run["id"])
        self.assertEqual(
            planning.checkpoints(self.work, "character"), {"旧进度": "done"}
        )

    def test_suspended_review_resumes_unfinished_only_and_undo_spans_all_calls(self):
        ids = self.seed("character", *[benign(attribute=f"属性{i}") for i in range(5)])
        before = self.book()["items"]
        with self.assertRaises(planning.Error):
            planning_review.run(
                self.task(ids), FakeClient([votes(3, "pending"), votes(1)])
            )
        (run,) = self.history()["runs"]
        self.assertEqual(run["processed"], 3)
        self.assertEqual(run["remaining"], ids[3:])
        self.assertEqual(run["counts"]["pending"], 3)
        for wrong in (ids[:1], ids[3:4], ids):
            with self.assertRaises(storage.Conflict):
                self.task(wrong, resume=run["id"])
        with self.assertRaises(storage.Conflict):
            self.task(ids[3:], mode="full", resume=run["id"])
        task = self.task(run["remaining"], resume=run["id"], model="other")
        self.assertNotEqual(
            task.estimate["version"],
            self.task(run["remaining"], model="other").estimate["version"],
        )
        client = FakeClient([votes(2)])
        planning_review.run(task, client)
        (call,) = client.chat.completions.calls
        self.assertEqual(call["model"], "other")
        self.assertNotIn("属性0", call["messages"][1]["content"])
        (final,) = self.history()["runs"]
        self.assertEqual(final["id"], run["id"])
        self.assertEqual((final["processed"], final["remaining"]), (5, []))
        entries = self.history(run_id=run["id"])["entries"]
        self.assertEqual([e["model"] for e in entries], ["reader"] * 3 + ["other"] * 2)
        self.assertTrue(all(e["reason"] for e in entries))
        self.assertEqual(
            [{**i, "history": []} for i in self.undo(run["id"])["items"]], before
        )

    def test_later_change_excluded_from_resume_and_blocks_stale_undo(self):
        ids = self.seed("character", *[benign(attribute=f"属性{i}") for i in range(5)])
        with self.assertRaises(planning.Error):
            planning_review.run(
                self.task(ids), FakeClient([votes(3, "pending"), votes(1)])
            )
        key = self.history()["runs"][0]["id"]
        self.batch([ids[-1]])
        run = self.history()["runs"][1]
        self.assertEqual(run["remaining"], ids[3:4])
        self.assertTrue(run["can_undo"])
        self.assertEqual(run["counts"]["skipped"], 1)
        self.batch([ids[0]])
        self.assertFalse(self.history()["runs"][-1]["can_undo"])
        before = self.book()
        with self.assertRaises(storage.Conflict):
            self.undo(key)
        self.assertEqual(before, self.book())

    def test_term_revision_and_ignored_plan_restore_together_after_atomic_failure(self):
        ids = self.seed("term", term(), term("永生"))
        before = self.book()["items"]
        task = self.task(ids, kind="term", mode="full")
        verdict = {"decision": "reject", "reason": "确认不适用", "evidence": [0]}
        planning_review.run(
            task,
            FakeClient(
                [
                    response(
                        reviews=[
                            {
                                **verdict,
                                "index": 0,
                                "decision": "revise",
                                "rules": [{"start": 272, "translation": "Undying"}],
                            },
                            {**verdict, "index": 1},
                        ]
                    )
                ]
            ),
        )
        (run,) = self.history("term")["runs"]
        self.assertEqual(run["counts"]["revise"], 1)
        self.assertEqual(run["counts"]["reject"], 1)
        after = self.book()
        saved = planning._write

        def fail(*args, **kwargs):
            if args[1] == ids[-1]:
                raise storage.Conflict("rollback")
            return saved(*args, **kwargs)

        with (
            patch.object(planning, "_write", side_effect=fail),
            self.assertRaises(storage.Conflict),
        ):
            self.undo(run["id"], "term")
        self.assertEqual(self.book(), after)
        restored = self.undo(run["id"], "term")["items"]
        self.assertEqual([{**i, "history": []} for i in restored], before)

    def test_large_book_pagination_and_no_undo_of_skipped_rows(self):
        ids = self.seed(
            "character", *[benign(attribute=f"属性{i}") for i in range(863)]
        )
        self.batch(ids)
        (run,) = self.history()["runs"]
        self.assertEqual(run["processed"], 863)
        self.assertEqual(len(self.history(run_id=run["id"])["entries"]), 20)
        self.assertEqual(len(self.history(run_id=run["id"], offset=860)["entries"]), 3)
        self.assertEqual(len(self.undo(run["id"])["items"]), 863)
        self.assertFalse(planning.active(self.work))
        terms = self.seed("term", term())
        self.global_file.write_text(json.dumps({"fixed_terms": {"不死": "Locked"}}))
        self.batch(terms, "term")
        (info,) = self.history("term")["runs"]
        self.assertEqual(info["counts"]["skipped"], 1)
        self.assertFalse(info["can_undo"])
