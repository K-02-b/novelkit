"""Book-local policy, evidence, review boundaries and private job submission."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_observer
from test_continuity import Workspace, response
from test_novelkit import FakeClient
from test_planning_agent import REVEAL, proposal

from novelkit import planning, planning_audit, storage
from webpanel.services import planning as service

YES = {"decision": "approve", "reason": "引文准确"}
RULE = {"start": 120, "instruction": "每个意识的自称应始终如一"}


class PlanningStore(Workspace):
    def setUp(self):
        super().setUp()
        self.chapter(120, REVEAL)

    def apply(self, action, **fields):
        return planning.update(
            self.work,
            {
                "action": action,
                "kind": "character",
                "version": planning.book(self.work)["version"],
                **fields,
            },
        )

    def publish(self, *plans, audit=False):
        return planning.publish(
            self.work,
            kind="character",
            plans=plans,
            model="M",
            completed={"九爷": "done"},
            reviews=[YES] * len(plans) if audit else None,
        )

    def test_optional_database_and_manual_open_world_rules(self):
        self.assertFalse(planning.active(self.work))
        self.assertEqual(planning.book(self.work)["items"], [])
        self.assertFalse((self.work / planning.FILE).exists())
        row = proposal(
            evidence=[],
            attribute="潮汐引起的意识轮换",
            aliases=["阿九"],
            rules=[
                {
                    "start": 1,
                    "end": 1,
                    "start_paragraph": 1,
                    "end_paragraph": 1,
                    "scene": "退潮时",
                    "viewpoint": "船主",
                    "instruction": "保留自称中的数字。",
                }
            ],
        )
        (item,) = self.apply("save", item=row)["items"]
        self.assertTrue(item["manual"])
        self.assertEqual(item["impact"], [{"chapter": 1, "paragraph": 1}])
        self.assertFalse(planning.active(self.work))
        key = item["id"]
        self.apply("approve", id=key)
        self.assertEqual(planning.active(self.work)[0]["attribute"], row["attribute"])
        self.apply("reject", id=key)
        self.assertFalse(planning.active(self.work))
        (item,) = self.apply("restore", id=key)["items"]
        self.assertEqual(item["status"], "pending")
        self.assertEqual(
            [h["status"] for h in item["history"]], ["rejected", "approved", "pending"]
        )
        with self.assertRaises(storage.Conflict):
            self.apply("approve", id=key, version="empty")

    def test_invalid_batch_rolls_back_and_replay_respects_edits(self):
        for bad in [
            proposal(evidence=[]),
            proposal(entity="他"),
            proposal(rules=[RULE, RULE]),
            proposal(rules=[{**RULE, "end": 10}]),
            proposal(rules=[{**RULE, "start": True}]),
            proposal(
                evidence=[{"chapter": 120, "paragraph": 1, "quote": "九爷说谎。"}]
            ),
        ]:
            with self.subTest(bad=bad), self.assertRaises(planning.Error):
                self.publish(proposal(), bad)
            self.assertFalse(planning.book(self.work)["items"])
            self.assertFalse(planning.checkpoints(self.work, "character"))
        self.assertEqual(self.publish(proposal(), proposal(reason="新理由")), 1)
        key = planning.book(self.work)["items"][0]["id"]
        self.apply("save", id=key, item=proposal(truth="人工修正"))
        self.assertEqual(self.publish(proposal()), 0)
        self.apply("reject", id=key)
        self.assertEqual(self.publish(proposal(rules=[RULE]), audit=True), 1)
        self.assertFalse(planning.active(self.work))
        self.assertEqual(planning.book(self.work)["items"][0]["truth"], "人工修正")

    def test_auto_review_preserves_high_risk_and_conflicting_items(self):
        self.publish(
            proposal(),
            proposal(revealed_at=1, rules=[{**RULE, "start": 1}]),
            proposal(rules=[RULE]),
            proposal(truth="另一个判断", rules=[RULE]),
            audit=True,
        )
        items = planning.book(self.work)["items"]
        self.assertEqual(
            [r["status"] for r in items], ["pending", "pending", "approved", "pending"]
        )
        self.assertTrue(items[-1]["blocked"])
        with self.assertRaises(storage.Conflict):
            self.apply("approve", id=items[-1]["id"])
        self.chapter(120, REVEAL + "原文已改")
        self.assertFalse(planning.active(self.work))
        self.assertTrue(all(x["stale"] for x in planning.book(self.work)["items"]))
        with self.assertRaises(storage.Conflict):
            self.apply("approve", id=items[0]["id"])

    def test_unverified_alias_or_future_change_requires_a_human(self):
        self.publish(
            proposal(aliases=["林舟"], rules=[RULE]),
            proposal(established_from=121, rules=[RULE]),
            audit=True,
        )
        self.assertFalse(planning.active(self.work))
        rows = planning.book(self.work)["items"]
        self.assertIn("别名", rows[0]["review"]["reason"])
        self.assertIn("提前", rows[1]["review"]["reason"])

    def test_broken_or_duplicate_audit_never_auto_approves(self):
        approved = {"index": 0, **YES}
        for reviews in [
            [approved, approved],
            [approved],
            [approved, {**approved, "index": 1, "reason": "sk-private"}],
        ]:
            client = FakeClient([response(reviews=reviews)])
            result = planning_audit.review(
                client, "M", "character", [proposal(), proposal()]
            )
            self.assertEqual(
                [row["decision"] for row in result], ["pending", "pending"]
            )
            self.assertNotIn("private", str(result))

    def test_database_does_not_follow_links(self):
        (self.work / planning.FILE).symlink_to(self.root / "other.db")
        with self.assertRaises(planning.Error):
            self.publish(proposal())
        self.assertFalse((self.root / "other.db").exists())


class PlanningService(unittest.TestCase):
    setUp = test_observer.ObserverTests.setUp
    saved_selection = test_observer.ObserverTests.saved_selection

    def test_consent_cost_and_credential_binding(self):
        selection = self.saved_selection(api_key="private-key")
        request = {**selection, "kind": "character", "targets": ["阿九"]}
        estimate = service.request(self.work, {"action": "estimate", **request})[
            "estimate"
        ]
        self.assertNotIn("private-key", str(estimate))
        start = {
            **request,
            "action": "start",
            "version": estimate["version"],
            "consent": True,
        }
        for changes in [
            {"api_key": "raw"},
            {"consent": 1},
            {"model": "observer-test"},
            {"audit": True},
            {"force": True},
        ]:
            with (
                self.subTest(changes=changes),
                self.assertRaises((planning.Error, storage.Conflict)),
            ):
                service.request(self.work, {**start, **changes})
        with patch.object(service.jobs, "start") as submit:
            service.request(self.work, start)
            args, kwargs = submit.call_args
            self.assertEqual(args[0], "plan-character")
            packet = json.loads(kwargs.pop("private_input"))
            self.assertEqual(packet["profile"]["selection"]["model"], "analysis-model")
            self.assertNotIn("private-key", repr((args, kwargs)))
            self.source.write_text("阿九打算去看海。", encoding="utf-8")
            with self.assertRaises(storage.Conflict):
                service.run(packet)
