"""Conflict cases use the same budget, sources and writes as ordinary review."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_review_merges as helpers
from test_novelkit import FakeClient
from test_review_lookups import answer
from test_review_merges import ALSO, CHANGE, greeting, votes
from test_story_review import ReviewCase, fact
from test_story_tools import lookup

from novelkit import story, story_review


class Arbitration(ReviewCase):
    seed = helpers.BatchMerges.seed

    def test_inconsistent_approved_history_is_compared_without_picking_a_winner(self):
        a, b, c = self.seed(greeting(1), greeting(2, CHANGE), greeting(3))
        self.human("approve", a, b)
        result = self.review("full", reply=votes({}))
        self.assertEqual(result["pending"], 1)
        rivals = self.snapshot()["items"][c]["review"]["conflicts"]
        self.assertEqual({r["id"] for r in rivals}, {a, b})

    def test_unsettled_same_batch_paraphrase_can_link_to_provisional_primary(self):
        a, b = self.seed(greeting(50), greeting(70, ALSO))
        questions = []

        def arbiter(*args, **kwargs):
            data = json.loads(args[3])["drafts"]
            questions.append(data)
            if len(questions) == 1:
                return votes({})(*args, **kwargs)
            return votes({b: {"decision": "merge", "target_id": a}})(*args, **kwargs)

        result = self.review("full", reply=arbiter)
        self.assertEqual((result["approved"], result["merged"]), (1, 1))
        (second,) = questions[1]
        self.assertEqual(second["arbitration"][0]["id"], a)
        self.assertEqual(second["related"][0]["id"], a)
        self.assertEqual(second["comparison"][0]["paragraph"], 50)
        self.assertEqual(self.snapshot()["items"][b]["target_id"], a)

    def test_competing_occupation_can_be_a_new_version_even_after_first_approval(self):
        a, b = self.seed(greeting(1), greeting(2, CHANGE))
        self.human("approve", a)
        client = FakeClient([answer(b), answer(b, "update", target_id=a)])
        result = story_review.run(self.work, client, "mock", mode="full")
        self.assertEqual(result["updated"], 1)
        self.assertEqual(self.snapshot()["items"][b]["value"], CHANGE)
        self.assertIn(
            "仲裁", client.chat.completions.calls[1]["messages"][0]["content"]
        )
        self.undo(result["batch_id"])
        self.assertEqual(self.snapshot()["items"][a]["status"], "approved")

    def test_agent_looks_ahead_then_discards_the_future_and_earlier_opinion(self):
        a, b = self.seed(greeting(1), greeting(2, CHANGE))
        self.human("approve", a)
        future = "后来的皇帝揭示了阴谋。"
        self.chapter(2, future)
        client = FakeClient(
            [
                answer(b),
                lookup("read_passage", chapter=2, paragraph=1),
                answer(b, "update", target_id=a, reason="后来的皇帝证实"),
                answer(b, "pending", reason="尚无独立证据", basis="uncertain"),
            ]
        )
        result = story_review.run(self.work, client, "mock", mode="full")
        self.assertEqual(result["pending"], 1)
        calls = client.chat.completions.calls
        self.assertIn(future, str(calls[-2]["messages"]))
        self.assertNotIn("后来的皇帝", str(calls[-1]["messages"]))
        self.assertNotIn("后来的皇帝", str(self.snapshot()))
        self.assertLessEqual(len(calls), story_review.MAX_CALLS)
        row = self.snapshot()["items"][b]
        self.assertEqual(row["review"]["conflicts"][0]["id"], a)
        self.undo(result["batch_id"])
        self.assertNotIn("review", self.snapshot()["items"][b])

    def test_unrelated_fact_may_take_a_new_topic_only_during_arbitration(self):
        self.chapter(1, "九爷是船主的女儿。\n九爷爱喝茶。")
        first = fact("九爷是船主的女儿。", kind="identity", topic="个人情况")
        later = fact("九爷爱喝茶。", kind="identity", topic="个人情况", paragraph=2)
        a, b = self.add(first, later)
        self.human("approve", a)
        client = FakeClient([answer(b), answer(b, "separate", topic="饮茶偏好")])
        result = story_review.run(self.work, client, "mock", mode="full")
        self.assertEqual(result["separated"], 1)
        rows = self.snapshot()["items"]
        self.assertEqual(rows[b]["topic"], "饮茶偏好")
        self.assertNotEqual(rows[a]["node_id"], rows[b]["node_id"])
        self.assertEqual(len(list(story._visible(list(rows.values()), 1, ""))), 2)
        self.assertEqual(self.add(later), [])
        self.undo(result["batch_id"])
        self.assertEqual(self.snapshot()["items"][b]["topic"], "个人情况")
        self.assertEqual(self.snapshot()["items"][b]["status"], "pending")

    def test_unselected_change_blocks_a_merge_without_becoming_an_approval_target(self):
        a, b, c = self.seed(greeting(50), greeting(55, CHANGE), greeting(60))
        self.human("approve", a)
        result = self.review(
            "full", ids=[c], reply=votes({c: {"decision": "merge", "target_id": a}})
        )
        self.assertEqual(result["pending"], 1)
        items = self.snapshot()["items"]
        self.assertIn("尚未核实", items[c]["review"]["reason"])
        self.assertNotIn("review", items[b])
        self.assertNotIn(b, str(items[c]["review"]))

    def test_same_summary_does_not_merge_separate_occurrences_of_an_event(self):
        first = fact("九爷登船。", topic="行程")
        other = fact("九爷再次登船。", topic="行程", value=first["value"], paragraph=2)
        self.seed(first, other)
        result = self.review("full", reply=votes({}))
        self.assertEqual(
            (result["approved"], result["merged"], result["pending"]), (1, 0, 1)
        )

    def test_conflicting_states_cannot_hide_each_other_for_a_private_audience(self):
        self.seed(
            greeting(1, known_by=["夏尔"]), greeting(2, CHANGE, known_by=["夏尔"])
        )
        result = self.review("full", reply=votes({}))
        self.assertEqual((result["approved"], result["pending"]), (1, 1))
        self.assertEqual(
            len(
                list(story._visible(list(self.snapshot()["items"].values()), 1, "夏尔"))
            ),
            1,
        )
