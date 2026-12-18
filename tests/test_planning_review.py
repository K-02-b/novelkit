"""Batch actions over previously generated translation plans."""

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
from test_planning_agent import REVEAL, SELECTION, proposal

from novelkit import llm, planning, storage
from novelkit import planning_review as review
from webpanel.services import planning as service


def term(entity="不死", translation="Immortality", **changes):
    return {
        "entity": entity,
        "truth": "禁忌之力，能复活",
        "rules": [{"start": 272, "translation": translation}],
        "revealed_at": 311,
        "evidence": [{"chapter": 311, "paragraph": 1, "quote": entity + "能复活。"}],
        **changes,
    }


class ReviewWorkspace(Workspace):
    def setUp(self):
        super().setUp()
        self.chapter(120, REVEAL)
        self.chapter(272, "他获得了不死。")
        self.chapter(311, "不死能复活。永生能复活。新生能复活。")

    def seed(self, kind, *rows, reviews=None):
        planning.publish(
            self.work,
            kind=kind,
            plans=rows,
            model="original",
            completed={"旧进度": "done"},
            reviews=reviews,
        )
        return [i["id"] for i in self.book()["items"] if i["kind"] == kind]

    def book(self):
        return planning.book(self.work)

    def batch(self, ids, kind="character", decision="approve", **kwargs):
        return service.request(
            self.work,
            {
                "action": "batch",
                "ids": ids,
                "kind": kind,
                "decision": decision,
                "version": self.book()["version"],
                **kwargs,
            },
        )


class ManualBatch(ReviewWorkspace):
    def test_all_pages_and_old_review_history(self):
        rows = [proposal(attribute=f"属性{i}") for i in range(43)]
        verdict = {"decision": "pending", "reason": "需核对"}
        ids = self.seed("character", *rows, reviews=[verdict] * len(rows))
        other = self.seed("term", term())[0]
        before = self.book()["items"]
        after = self.batch(ids)
        self.assertEqual(after["batch"], {"changed": 43, "skipped": []})
        self.assertEqual(len(planning.active(self.work)), 43)
        for item, original in zip(after["items"][:-1], before):
            self.assertTrue(item["manual"])
            self.assertEqual(item["model"], "original")
            self.assertEqual(item["history"][0]["review"], original["review"])
        self.assertEqual(after["items"][-1], before[-1])
        self.assertEqual(
            planning.checkpoints(self.work, "character"), {"旧进度": "done"}
        )
        result = self.batch([other], "term", "reject")
        self.assertEqual(result["items"][-1]["status"], "rejected")
        self.assertEqual(result["items"][:-1], after["items"][:-1])

    def test_stale_wrong_kind_replay_and_invalid_selection_are_atomic(self):
        a, b = self.seed("character", proposal(), proposal(attribute="另一个"))
        (t,) = self.seed("term", term())
        version = self.book()["version"]
        self.batch([b])
        before = self.book()
        for keys in ([a, t], [a, b], [a, a], [a, "0" * 32], [], ["wrong"], [None], a):
            with self.assertRaises((planning.Error, storage.Conflict)):
                self.batch(keys)
        with self.assertRaises(storage.Conflict):
            self.batch([a], version=version)
        self.assertEqual(self.book(), before)

    def test_skip_both_overlaps_and_locked_term_without_stopping_batch(self):
        ids = self.seed(
            "term", term(), term(translation="Undying"), term("永生"), term("新生")
        )
        self.global_file.write_text(json.dumps({"fixed_terms": {"永生": "Eternity"}}))
        result = self.batch(ids, "term")
        self.assertEqual(result["batch"]["changed"], 1)
        self.assertEqual({s["id"] for s in result["batch"]["skipped"]}, set(ids[:3]))
        self.assertEqual(
            [i["status"] for i in result["items"]], ["pending"] * 3 + ["approved"]
        )
        self.assertTrue(all(not i["history"] for i in result["items"][:3]))
        self.assertEqual(self.batch([ids[0]], "term")["batch"]["changed"], 1)
        self.assertEqual(self.batch([ids[1]], "term")["batch"]["changed"], 0)

    def test_stale_citations_are_never_approved(self):
        ids = self.seed("character", proposal())
        self.chapter(120, "原文替换")
        before = self.book()
        self.assertEqual(self.batch(ids)["batch"]["changed"], 0)
        self.assertEqual(self.book(), before)
        self.assertEqual(self.batch(ids, decision="reject")["batch"]["changed"], 1)


def benign(**changes):
    return proposal(
        rules=[{"start": 120, "instruction": "区分三个意识的语气。"}], **changes
    )


def votes(n=1, decision="approve"):
    return response(
        reviews=[
            {"index": i, "decision": decision, "reason": "已根据引文核实。"}
            for i in range(n)
        ]
    )


class IndependentReview(ReviewWorkspace):
    def plan(self, ids, kind="character", mode="smart", **changes):
        return review.plan(
            self.work,
            kind=kind,
            ids=ids,
            mode=mode,
            selection=SELECTION,
            plan_version=self.book()["version"],
            **changes,
        )

    def test_old_drafts_independent_model_and_conservative_review(self):
        old_vote = {"decision": "pending", "reason": "原复核结论"}
        ids = self.seed(
            "character", benign(), proposal(attribute="伪装"), reviews=[old_vote] * 2
        )
        task = self.plan(ids)
        client = FakeClient([votes(2)])
        self.assertEqual(review.run(task, client), {"approve": 1, "pending": 1})
        (call,) = client.chat.completions.calls
        self.assertEqual(call["model"], "reader")
        for private in [
            *ids,
            "digest",
            "原复核结论",
            "原复核理由",
            "original",
            "他获得了不死。",
        ]:
            self.assertNotIn(private, call["messages"][1]["content"])
        confirmed, uncertain = self.book()["items"]
        self.assertEqual(confirmed["status"], "approved")
        self.assertEqual(confirmed["history"][0]["review"], old_vote)
        self.assertEqual(confirmed["review"]["model"], "reader")
        self.assertEqual(confirmed["model"], "original")
        self.assertEqual(uncertain["status"], "pending")
        self.assertIn("提前", uncertain["review"]["reason"])
        self.assertEqual(
            planning.checkpoints(self.work, "character"), {"旧进度": "done"}
        )

    def test_evidence_required_locked_or_stale_plans_skip_and_do_not_cost_calls(self):
        self.global_file.write_text(json.dumps({"fixed_terms": {"永生": "Eternity"}}))
        ids = self.seed("term", term("永生"), term("新生"))
        self.assertEqual(self.plan(ids, kind="term").estimate["skipped"], 1)
        self.chapter(311, "数据已经更新。")
        task = self.plan(ids, "term")
        self.assertEqual((task.estimate["calls"], task.estimate["skipped"]), (0, 2))
        planning.update(
            self.work,
            {
                "action": "save",
                "kind": "character",
                "item": proposal(evidence=[]),
                "version": self.book()["version"],
            },
        )
        manual = self.book()["items"][-1]
        self.assertEqual(self.plan([manual["id"]]).estimate["calls"], 0)

    def test_original_changed_during_model_request_does_not_commit(self):
        task = self.plan(self.seed("term", term()), "term")

        def change(*args, **kwargs):
            self.global_file.write_text(
                json.dumps({"fixed_terms": {"不死": "Undying"}})
            )
            return votes()

        with (
            patch.object(llm, "call_chat", side_effect=change),
            self.assertRaises(storage.Conflict),
        ):
            review.run(task, object())
        (item,) = self.book()["items"]
        self.assertEqual(item["status"], "pending")
        self.assertFalse(item["history"])

    def test_partial_response_stops_cleanly_and_keeps_previous_batches(self):
        ids = self.seed("character", *[benign(attribute=f"属性{i}") for i in range(4)])
        task = self.plan(ids)
        self.assertEqual(task.estimate["calls"], 2)
        with self.assertRaises(planning.Error):
            review.run(task, FakeClient([votes(3), votes(2)]))
        rows = self.book()["items"]
        self.assertEqual([r["status"] for r in rows], ["approved"] * 3 + ["pending"])
        self.assertFalse(rows[-1]["history"])

    def test_pending_changed_after_estimate_blocks_privacy_sensitive_send(self):
        ids = self.seed("character", benign())
        task = self.plan(ids)
        self.batch(ids)
        client = FakeClient([])
        with self.assertRaises(storage.Conflict):
            review.run(task, client)
        self.assertFalse(client.chat.completions.calls)


class ReviewService(unittest.TestCase):
    setUp = test_observer.ObserverTests.setUp
    saved_selection = test_observer.ObserverTests.saved_selection

    def test_binding_and_private_credential_delivery(self):
        selection = self.saved_selection(api_key="secret-value")
        raw = proposal(
            entity="阿九",
            evidence=[{"chapter": 2, "paragraph": 2, "quote": "阿九是林舟的妹妹。"}],
        )
        planning.publish(
            self.work,
            kind="character",
            plans=[raw, {**raw, "attribute": "外观"}],
            model="old",
            completed={},
        )
        book = planning.book(self.work)
        options = {
            **selection,
            "kind": "character",
            "mode": "smart",
            "ids": [i["id"] for i in book["items"]],
            "plan_version": book["version"],
        }
        estimate = service.request(self.work, {**options, "action": "review-estimate"})[
            "estimate"
        ]
        request = {
            **options,
            "action": "review-start",
            "version": estimate["version"],
            "consent": True,
        }
        for change in (
            {"consent": 1},
            {"ids": options["ids"][:1]},
            {"mode": "wrong"},
            {"api_key": "inline"},
            {"model": "observer-test"},
            {"plan_version": "old"},
        ):
            with (
                self.subTest(change=change),
                self.assertRaises((planning.Error, storage.Conflict)),
            ):
                service.request(self.work, {**request, **change})
        with patch.object(service.jobs, "start") as submit:
            service.request(self.work, request)
        args, kwargs = submit.call_args
        self.assertEqual(args[0], "plan-review-character")
        packet = json.loads(kwargs.pop("private_input"))
        self.assertEqual(packet["profile"]["selection"], selection)
        self.assertNotIn("secret-value", str((args, kwargs, estimate)))
        self.source.write_text("已改写。")
        with self.assertRaises(storage.Conflict):
            service.run(packet)


class AutomaticReview(ReviewWorkspace):
    def plan(self, ids, kind="term", mode="full"):
        return review.plan(
            self.work,
            kind=kind,
            ids=ids,
            mode=mode,
            selection=SELECTION,
            plan_version=self.book()["version"],
        )

    def apply(self, task, *votes):
        client = FakeClient(
            [
                response(
                    reviews=[
                        {
                            "index": i,
                            "decision": "approve",
                            "reason": "按原文使用，不提前揭露。",
                            "evidence": [0],
                            **vote,
                        }
                        for i, vote in enumerate(votes)
                    ]
                )
            ]
        )
        return review.run(task, client)

    def test_full_corrects_and_approves_early_term_but_keeps_existing_plan(self):
        ids = self.seed("term", term(), term("永生"), term("新生"))
        task = self.plan(ids)
        changes = [{"start": 272, "translation": "Everlasting Life"}]
        actions = {
            "不死": {},
            "永生": {"decision": "revise", "rules": changes},
            "新生": {"decision": "reject"},
        }
        self.assertEqual(
            self.apply(task, *(actions[p["entity"]] for p in task.pending)),
            {"approve": 1, "revise": 1, "reject": 1},
        )
        early, revised, rejected = self.book()["items"]
        self.assertEqual(early["status"], "approved")
        self.assertEqual(early["review"]["evidence"], [0])
        self.assertEqual(revised["rules"][0]["translation"], "Everlasting Life")
        self.assertEqual(
            revised["history"][0]["rules"][0]["translation"], "Immortality"
        )
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(
            {i["entity"] for i in planning.active(self.work, "term")}, {"不死", "永生"}
        )

    def test_cannot_revise_an_existing_human_rule_or_create_a_lock_conflict(self):
        self.global_file.write_text(
            json.dumps({"fixed_terms": {"不死": "Immortality"}})
        )
        ids = self.seed("term", term())
        self.apply(
            self.plan(ids),
            {
                "decision": "revise",
                "rules": [{"start": 272, "translation": "Deathless"}],
            },
        )
        record = self.book()["items"][0]
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["rules"][0]["translation"], "Immortality")
        self.assertIn("人工指定", record["review"]["reason"])
        manual = planning.update(
            self.work,
            {
                "action": "save",
                "kind": "character",
                "item": proposal(),
                "version": self.book()["version"],
            },
        )["items"][-1]
        task = self.plan([manual["id"]], "character")
        self.apply(
            task, {"decision": "revise", "rules": [{"start": 1, "instruction": "改写"}]}
        )
        self.assertEqual(self.book()["items"][-1]["rules"], manual["rules"])
        self.assertEqual(self.book()["items"][-1]["status"], "pending")

    def test_overlapping_approvals_do_not_win_by_row_order_or_bypass_human_rejection(
        self,
    ):
        ids = self.seed("character", benign(), benign(truth="另一个解释"))
        self.assertFalse(self.plan(ids, "character", "smart").pending)
        self.apply(self.plan(ids, "character"), {}, {})
        self.assertFalse(planning.active(self.work))
        self.batch(ids[:1], decision="reject")
        for mode in ("full", "smart"):
            self.assertFalse(self.plan(ids[1:], "character", mode).pending)

    def test_revised_ranges_cannot_override_approved_rules(self):
        ids = self.seed("character", benign(), proposal(truth="仅用于早期"))
        self.batch(ids[:1])
        original = self.book()["items"][0]
        self.apply(
            self.plan(ids[1:], "character"),
            {
                "decision": "revise",
                "rules": [{"start": 111, "instruction": "叙述用语"}],
            },
        )
        old, new = self.book()["items"]
        self.assertEqual(old, original)
        self.assertEqual(new["status"], "pending")
        self.assertIn("已有生效规划", new["review"]["reason"])
