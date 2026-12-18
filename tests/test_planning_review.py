"""Batch actions over previously generated translation plans."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_continuity import Workspace
from test_planning_agent import REVEAL, proposal

from novelkit import planning, storage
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
