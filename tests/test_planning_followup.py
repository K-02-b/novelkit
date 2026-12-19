"""Linked generation and review use real manifests and two offline model clients."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_observer
from test_continuity import response
from test_novelkit import FakeClient, FakeHTTPError
from test_planning_agent import REVEAL, proposal
from test_planning_review import benign, term, votes

from novelkit import planning, planning_agent, planning_audit, storage, story_tools
from webpanel.services import planning as service


def client(*replies):
    fake = FakeClient(replies)
    fake.close = Mock()
    return fake


class LinkedReview(unittest.TestCase):
    saved_selection = test_observer.ObserverTests.saved_selection

    def setUp(self):
        test_observer.ObserverTests.setUp(self)
        (self.work / "120_origin.txt").write_text(REVEAL, encoding="utf-8")
        (self.work / "311_origin.txt").write_text("不死能复活。", encoding="utf-8")
        author = self.saved_selection(api_key="author-key")
        reviewer = self.saved_selection(name="独立审核", api_key="critic-key")
        self.choice = {
            **author,
            "profile_version": reviewer["profile_version"],
            "kind": "character",
            "targets": ["九爷"],
            "review": {
                "mode": "smart",
                "profile_id": reviewer["profile_id"],
                "model": "observer-test",
            },
        }

    def estimate(self):
        return service.request(self.work, {**self.choice, "action": "estimate"})[
            "estimate"
        ]

    def packet(self):
        estimate = self.estimate()
        with patch.object(service.jobs, "start") as queue:
            service.request(
                self.work,
                dict(
                    self.choice,
                    action="start",
                    consent=True,
                    version=estimate["version"],
                ),
            )
        args, kwargs = queue.call_args
        packet = json.loads(kwargs.pop("private_input"))
        for secret in ("author-key", "critic-key"):
            self.assertNotIn(secret, str((estimate, args, kwargs)))
        return packet

    def history(self):
        return service.request(
            self.work, {"action": "review-history", "kind": self.choice["kind"]}
        )["runs"]

    def test_opt_in_binds_both_models_policy_and_budget_before_launch(self):
        smart = self.estimate()
        self.assertEqual(
            smart["review"], {"mode": "smart", "model": "observer-test", "max_calls": 4}
        )
        self.assertEqual(smart["max_calls"], story_tools.MAX_ATTEMPTS + 4)
        self.assertFalse(smart["audit"])
        self.assertFalse((self.work / planning.FILE).exists())
        review = self.choice["review"]
        start = dict(
            self.choice, action="start", consent=True, version=smart["version"]
        )
        with patch.object(service.jobs, "start") as queue:
            for change in (
                {"review": {**review, "mode": "full"}},
                {"review": {**review, "profile_id": self.choice["profile_id"]}},
                {"review": {**review, "model": "analysis-model"}},
                {"review": {**review, "model": "missing"}},
                {"review": {**review, "api_key": "inline"}},
                {"review": {**review, "mode": "manual"}},
                {"review": None},
                {"audit": True},
                {"consent": 1},
            ):
                with (
                    self.subTest(change=change),
                    self.assertRaises((planning.Error, storage.Conflict)),
                ):
                    service.request(self.work, {**start, **change})
            with (
                patch.object(planning_audit, "SYSTEM", "变更"),
                self.assertRaises(storage.Conflict),
            ):
                service.request(self.work, start)
            with self.assertRaises(storage.Conflict):
                service.request(
                    self.work, {k: v for k, v in start.items() if k != "review"}
                )
            queue.assert_not_called()
        packet = self.packet()
        packet["review"]["mode"] = "full"
        with (
            patch.object(service.llm, "create_client") as create,
            self.assertRaises(storage.Conflict),
        ):
            service.run(packet)
        create.assert_not_called()

    def test_smart_only_new_deduplicated_rows_and_undo(self):
        old = benign(attribute="旧草稿")
        planning.publish(
            self.work, kind="character", model="old", plans=[old], completed={}
        )
        before = planning.book(self.work)["items"][0]
        author = client(response(plans=[old, benign(), benign()]))
        reviewer = client(votes())
        with patch.object(
            service.llm, "create_client", side_effect=[author, reviewer]
        ) as create:
            service.run(self.packet())
        self.assertEqual(
            [c.kwargs["api_key"] for c in create.call_args_list],
            ["author-key", "critic-key"],
        )
        self.assertEqual(author.chat.completions.calls[0]["model"], "analysis-model")
        (call,) = reviewer.chat.completions.calls
        self.assertEqual(call["model"], "observer-test")
        self.assertNotIn("旧草稿", str(call["messages"]))
        author.close.assert_called_once()
        reviewer.close.assert_called_once()
        first, new = planning.book(self.work)["items"]
        self.assertEqual(first, before)
        self.assertEqual(new["status"], "approved")
        self.assertEqual(new["review"]["model"], "observer-test")
        self.assertEqual(new["model"], "analysis-model")
        (run,) = self.history()
        self.assertEqual(run["counts"]["approve"], 1)
        undone = service.request(
            self.work,
            {
                "action": "review-undo",
                "kind": "character",
                "run_id": run["id"],
                "version": planning.book(self.work)["version"],
            },
        )
        self.assertEqual(undone["items"][0], before)
        self.assertEqual(undone["items"][1]["status"], "pending")
        self.choice["review"]["mode"] = "full"
        empty = self.estimate()
        self.assertEqual(
            (empty["calls"], empty["max_calls"], empty["review"]["max_calls"]),
            (0, 0, 0),
        )
        self.choice["force"] = True
        with patch.object(
            service.llm,
            "create_client",
            return_value=client(response(plans=[old, benign()])),
        ) as create:
            service.run(self.packet())
        create.assert_called_once()
        self.assertEqual(len(self.history()), 1)

    def test_full_term_review_can_revise_and_keeps_the_original(self):
        self.choice.update(kind="term", targets=["不死"])
        self.choice["review"]["mode"] = "full"
        estimate = self.estimate()
        self.assertEqual(estimate["review"]["max_calls"], 4 * story_tools.MAX_ATTEMPTS)
        self.assertEqual(estimate["max_calls"], 5 * story_tools.MAX_ATTEMPTS)
        revision = {
            "index": 0,
            "decision": "revise",
            "reason": "按照后文更正。",
            "evidence": [0],
            "rules": [{"start": 272, "translation": "Undying"}],
        }
        reviewer = client(response(reviews=[revision]))
        with patch.object(
            service.llm,
            "create_client",
            side_effect=[client(response(plans=[term()])), reviewer],
        ):
            service.run(self.packet())
        self.assertIn("tools", reviewer.chat.completions.calls[0])
        (row,) = planning.book(self.work)["items"]
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["rules"][0]["translation"], "Undying")
        self.assertEqual(row["history"][0]["rules"][0]["translation"], "Immortality")
        self.assertEqual(self.history()[0]["counts"]["revise"], 1)

    def test_human_changes_before_review_are_not_sent_or_replaced(self):
        original_run = planning_agent.run

        def edit(*args, **kwargs):
            count = original_run(*args, **kwargs)
            book = planning.book(self.work)
            planning.update(
                self.work,
                {
                    "action": "save",
                    "kind": "character",
                    "id": book["items"][0]["id"],
                    "item": benign(attribute="人工决定"),
                    "version": book["version"],
                },
            )
            return count

        author = client(response(plans=[benign(), benign(attribute="习惯")]))
        reviewer = client(votes())
        with (
            patch.object(planning_agent, "run", side_effect=edit),
            patch.object(service.llm, "create_client", side_effect=[author, reviewer]),
        ):
            service.run(self.packet())
        self.assertNotIn("人工决定", str(reviewer.chat.completions.calls))
        manual, approved = planning.book(self.work)["items"]
        self.assertTrue(manual["manual"])
        self.assertEqual(manual["status"], "pending")
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(self.history()[0]["counts"]["skipped"], 1)

    def test_protected_conflicts_are_recorded_without_opening_a_reviewer(self):
        author = client(response(plans=[benign(), benign(truth="另一种解释")]))
        with patch.object(service.llm, "create_client", side_effect=[author]) as create:
            service.run(self.packet())
        create.assert_called_once()
        (run,) = self.history()
        self.assertEqual(run["counts"]["skipped"], 2)
        self.assertEqual(run["remaining"], [])

    def test_generation_failure_already_has_a_resumable_manifest(self):
        self.choice["targets"] = ["九爷", "阿九", "林舟", "不死"]
        author = client(response(plans=[benign()]), FakeHTTPError("SECRET", 401))
        with (
            patch.object(service.llm, "create_client", side_effect=[author]),
            self.assertRaises(planning.Error),
        ):
            service.run(self.packet())
        (run,) = self.history()
        self.assertEqual(run["remaining"], [planning.book(self.work)["items"][0]["id"]])
        self.assertEqual(self.estimate()["targets"], ["不死"])

    def test_multiple_batches_share_one_run_and_resume_only_unfinished_rows(self):
        self.choice["targets"] = ["九爷", "阿九", "林舟", "不死"]
        other = proposal(entity="不死", evidence=term()["evidence"])
        author = client(
            response(plans=[benign(attribute=f"属性{i}") for i in range(3)]),
            response(plans=[other]),
        )
        with (
            patch.object(
                service.llm,
                "create_client",
                side_effect=[author, client(votes(3), votes(2))],
            ),
            self.assertRaises(planning.Error),
        ):
            service.run(self.packet())
        (run,) = self.history()
        book = planning.book(self.work)
        self.assertEqual((run["total"], run["processed"]), (4, 3))
        self.assertEqual(run["remaining"], [book["items"][3]["id"]])
        self.assertEqual(self.estimate()["calls"], 0)
        self.choice = {
            **self.choice["review"],
            "kind": "character",
            "profile_version": self.choice["profile_version"],
            "ids": run["remaining"],
            "mode": run["mode"],
            "plan_version": book["version"],
            "resume": run["id"],
        }
        estimate = service.request(
            self.work, {**self.choice, "action": "review-estimate"}
        )["estimate"]
        self.assertEqual(estimate["calls"], 1)
        with patch.object(service.jobs, "start") as queue:
            service.request(
                self.work,
                dict(
                    self.choice,
                    action="review-start",
                    consent=True,
                    version=estimate["version"],
                ),
            )
        with patch.object(service.llm, "create_client", return_value=client(votes())):
            service.run(json.loads(queue.call_args.kwargs["private_input"]))
        (done,) = self.history()
        self.assertTrue(done["can_undo"])
        self.assertEqual((done["id"], done["remaining"]), (run["id"], []))

    def test_legacy_audit_stays_single_client(self):
        del self.choice["review"]
        self.choice["audit"] = True
        author = client(response(plans=[benign()]), votes())
        with patch.object(service.llm, "create_client", side_effect=[author]) as create:
            service.run(self.packet())
        create.assert_called_once()
        self.assertTrue(planning.active(self.work))
        self.assertEqual(self.history(), [])
