"""Batch anchors, parallel citations, dependency order and review scope."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_story_review import ReviewCase

from novelkit import story

VALUE = "艾薇儿称领主夏尔为“夏尔大人”。"
ALSO = "艾薇儿对夏尔使用“夏尔大人”这一称呼。"
CHANGE = "艾薇儿改称夏尔为“陛下”。"


def greeting(paragraph, value=VALUE, **kw):
    return {
        "chapter": 1,
        "kind": "relationship",
        "subject": "艾薇儿",
        "object": "夏尔",
        "topic": "称呼",
        "paragraph": paragraph,
        "quote": f"艾薇儿第{paragraph}次喊道：“夏尔大人！”"
        if value != CHANGE
        else "艾薇儿改口向夏尔喊道：“陛下！”",
        "value": value,
        **kw,
    }


def votes(proposals):
    def reply(*args, **kwargs):
        return {
            "reviews": [
                {
                    "id": r["id"],
                    "decision": "approve",
                    "basis": "direct",
                    "evidence": "quote",
                    "reason": "称呼明确",
                    **proposals.get(r["id"], {}),
                }
                for r in reversed(json.loads(args[3])["drafts"])
            ]
        }

    return reply


class BatchMerges(ReviewCase):
    def seed(self, *rows):
        lines = ["之前。" for _ in range(max(r["paragraph"] for r in rows))]
        for row in rows:
            lines[row["paragraph"] - 1] = row["quote"]
        self.chapter(1, "\n".join(lines))
        return self.add(*rows)

    def test_same_batch_keeps_both_quotes_and_undo_restores_drafts(self):
        data = [greeting(50), greeting(60)]
        a, b = self.seed(*data)
        result = self.review("full", reply=votes({}))
        self.assertEqual(
            (result["approved"], result["merged"], result["pending"]), (1, 1, 0)
        )
        rows = self.snapshot()["items"]
        self.assertEqual(rows[b]["target_id"], a)
        self.assertNotEqual(rows[a]["quote"], rows[b]["quote"])
        self.assertEqual(self.add(*data), [])
        self.undo(result["batch_id"])
        for row in self.snapshot()["items"].values():
            self.assertEqual((row["operation"], row["status"]), ("create", "pending"))

    def test_model_can_choose_a_better_main_record_and_undo_in_dependency_order(self):
        a, b = self.seed(greeting(50, ALSO), greeting(60))
        result = self.review(
            "full", reply=votes({a: {"decision": "merge", "target_id": b}})
        )
        self.assertEqual((result["approved"], result["merged"]), (1, 1))
        row = self.snapshot()["items"][a]
        self.assertEqual((row["value"], row["target_id"]), (VALUE, b))
        self.undo(result["batch_id"])
        self.assertEqual(self.snapshot()["items"][a]["value"], ALSO)

    def test_parallel_source_can_be_earlier_than_manual_anchor_but_not_a_state_change(
        self,
    ):
        a, b, c = self.seed(greeting(50), greeting(60), greeting(55, CHANGE))
        self.human("approve", b)
        result = self.review(
            "full", reply=votes({c: {"decision": "update", "target_id": b}})
        )
        self.assertEqual((result["merged"], result["pending"]), (1, 1))
        self.assertEqual(self.snapshot()["items"][a]["target_id"], b)
        self.undo(result["batch_id"])
        self.assertEqual(self.snapshot()["items"][b]["status"], "approved")

    def test_state_can_follow_a_new_primary_and_later_merge_to_the_new_version(self):
        a, b, c = self.seed(greeting(1), greeting(2, CHANGE), greeting(3, CHANGE))
        result = self.review(
            "full", reply=votes({b: {"decision": "update", "target_id": a}})
        )
        self.assertEqual(
            (result["approved"], result["updated"], result["merged"]), (1, 1, 1)
        )
        rows = self.snapshot()["items"]
        self.assertEqual(rows[c]["target_id"], b)
        self.assertEqual(
            [r["id"] for r in story._visible(list(rows.values()), 1, "")], [b]
        )
        self.undo(result["batch_id"])

    def test_shared_label_does_not_authorize_a_cycle_or_out_of_scope_target(self):
        a, b, c = self.seed(greeting(1), greeting(2), greeting(3))
        result = self.review(
            "full",
            ids=[a, b],
            reply=votes(
                {
                    a: {"decision": "merge", "target_id": b},
                    b: {"decision": "merge", "target_id": a},
                }
            ),
        )
        self.assertEqual(result["pending"], 2)
        result = self.review(
            "full",
            ids=[b],
            force=True,
            reply=votes({b: {"decision": "merge", "target_id": c}}),
        )
        self.assertEqual(result["pending"], 1)
        self.assertNotIn("review", self.snapshot()["items"][c])

    def test_many_identical_records_cross_batch_boundaries(self):
        keys = self.seed(*(greeting(n) for n in range(1, 20)))
        result = self.review("full", reply=votes({}))
        self.assertEqual((result["approved"], result["merged"]), (1, 18))
        rows = self.snapshot()["items"]
        self.assertEqual({rows[k]["target_id"] for k in keys[1:]}, {keys[0]})
        self.undo(result["batch_id"])

    def test_smart_and_unselected_drafts_do_not_receive_extra_authority(self):
        a, b = self.seed(greeting(1), greeting(2))
        self.assertEqual(self.review("smart", reply=votes({}))["pending"], 2)
        result = self.review("full", force=True, ids=[b], reply=votes({}))
        self.assertEqual(result["approved"], 1)
        self.assertEqual(self.snapshot()["items"][a]["status"], "pending")
