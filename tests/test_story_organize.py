"""Whole-book consolidation uses only approved facts and can roll back a whole run."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_novelkit import FakeClient, FakeResponse
from test_story_review import ReviewCase

from novelkit import memory, storage, story, story_organize


def answer(*ids, decision="merge"):
    return FakeResponse(
        json.dumps({"decisions": [{"id": key, "decision": decision} for key in ids]})
    )


class Organize(ReviewCase):
    def member(self, chapter, *, label="大人", status="approve", **options):
        line = f"艾薇儿说：“夏尔{label}，请留步。”"
        self.chapter(chapter, line)
        row = {
            "subject": "艾薇儿",
            "object": "夏尔",
            "kind": "relationship",
            "topic": "称呼",
            "value": f"艾薇儿称夏尔为夏尔{label}。",
            "quote": line,
            "chapter": chapter,
            "paragraph": 1,
            **options,
        }
        (key,) = self.add(row)
        if status:
            self.human(status, key)
        return key

    def organize(self, client, **options):
        return story_organize.run(self.work, client, "saved-model", **options)

    def raw(self):
        with story._database(self.work) as db:
            return (
                list(db.execute("SELECT * FROM facts ORDER BY id")),
                list(db.execute("SELECT * FROM revision_sources ORDER BY fact_id")),
            )

    def test_read_only_estimate_and_noop(self):
        self.assertEqual(story_organize.plan(self.work)["count"], 0)
        self.assertFalse((self.work / story.FILE).exists())
        self.member(1)
        other = self.member(2)
        before = self.raw()
        plan = story_organize.plan(self.work)
        client = FakeClient([answer(other, decision="keep")])
        self.assertEqual(self.organize(client, version=plan["version"])["kept"], 1)
        self.assertEqual(self.raw(), before)
        self.assertEqual(story_organize.plan(self.work)["version"], plan["version"])
        self.assertFalse(self.snapshot()["review_batches"])

    def test_equivalent_later_sources_keep_history_and_undo_to_approved(self):
        anchor = self.member(1)
        other = self.member(2, value="夏尔被艾薇儿敬称为夏尔大人。")
        last = self.member(3)
        self.member(4, status="")
        self.member(5, status="reject")
        before = self.raw()
        plan = story_organize.plan(self.work)
        self.assertEqual((plan["count"], plan["groups"], plan["calls"]), (2, 1, 1))
        client = FakeClient([answer(other, last)])
        result = self.organize(client, version=plan["version"])
        self.assertEqual(result["merged"], 2)
        (call,) = client.chat.completions.calls
        self.assertEqual(call["model"], "saved-model")
        pairs = json.loads(call["messages"][-1]["content"])["pairs"]
        self.assertEqual([p["candidate"]["id"] for p in pairs], [other, last])
        self.assertNotIn("digest", str(call))
        snapshot = self.snapshot()
        for key in [other, last]:
            row = snapshot["items"][key]
            self.assertEqual(
                (row["status"], row["operation"], row["target_id"]),
                ("approved", "merge", anchor),
            )
            self.assertEqual(
                [v["action"] for v in row["revisions"]], ["approve", "merge"]
            )
            self.assertEqual(row["value"], snapshot["items"][anchor]["value"])
            self.assertEqual(row["quote"], row["revisions"][-1]["before"]["quote"])
        self.assertEqual(story_organize.plan(self.work)["count"], 0)
        self.assertEqual(snapshot["review_batches"][0]["mode"], "organize")
        self.undo(result["batch_id"])
        self.assertEqual(before, self.raw())
        self.assertTrue(self.snapshot()["review_batches"][0]["undone"])
        with self.assertRaises(storage.Conflict):
            self.undo(result["batch_id"])

    def test_no_crossing_state_changes_stale_references_or_private_facts(self):
        self.member(1)
        self.member(2, known_by=["夏尔"])
        self.member(3)
        self.member(4, topic="其他")
        self.member(5, known_from=6)
        self.member(6)
        self.member(7)
        self.chapter(7, "该段已改写。")
        self.member(8)
        change = self.member(
            9,
            label="陛下",
            operation="update",
            target_id=next(
                row["id"]
                for row in self.snapshot()["items"].values()
                if row["chapter"] == 8
            ),
        )
        repeat = self.member(10, label="陛下")
        plan = story_organize.plan(self.work)
        self.assertEqual(plan["count"], 1)
        client = FakeClient([answer(repeat)])
        self.assertEqual(self.organize(client)["merged"], 1)
        self.assertEqual(self.snapshot()["items"][repeat]["target_id"], change)
        self.assertEqual(self.snapshot()["items"][change]["operation"], "update")

    def test_cannot_rewrite_an_anchor_with_a_dependent_draft(self):
        self.member(1)
        protected = self.member(2)
        self.member(3, operation="append", target_id=protected, status="")
        self.assertEqual(story_organize.plan(self.work)["count"], 0)
        fresh = self.member(4)
        self.assertEqual(story_organize.plan(self.work)["count"], 0)
        repeat = self.member(5)
        self.assertEqual(self.organize(FakeClient([answer(repeat)]))["merged"], 1)
        self.assertEqual(self.snapshot()["items"][repeat]["target_id"], fresh)

    def test_pending_transition_is_a_boundary_but_never_sent_to_the_organizer(self):
        self.member(1)
        transition = self.member(2, label="陛下", status="")
        restored = self.member(3)
        self.assertEqual(story_organize.plan(self.work)["count"], 0)
        repeat = self.member(4)
        client = FakeClient([answer(repeat)])
        self.assertEqual(self.organize(client)["merged"], 1)
        self.assertNotIn(transition, str(client.chat.completions.calls))
        self.assertNotIn("陛下", str(client.chat.completions.calls))
        self.human("approve", transition)
        rows = self.snapshot()["items"]
        self.assertEqual(rows[restored]["operation"], "create")
        self.assertEqual(rows[repeat]["target_id"], restored)

    def test_tagged_events_require_a_citation_to_the_same_occurrence(self):
        lines = [
            "夏尔来到港口。",
            "第二天，夏尔再次来到港口。",
            "他回想起夏尔第二天的到访。",
        ]
        rows = []
        for n, line in enumerate(lines, 1):
            self.chapter(n, line)
            rows.append(
                {
                    "kind": "event",
                    "topic": "到访",
                    "subject": "夏尔",
                    "value": "夏尔来到港口。",
                    "quote": line,
                    "chapter": n,
                    "paragraph": 1,
                }
            )
        first, second, retelling = self.add(*rows)
        self.human("approve", first, second)
        self.assertEqual(story_organize.plan(self.work)["count"], 0)
        source = {"chapter": 2, "paragraph": 1, "quote": lines[1]}
        proof = story.review_citations(
            self.work, rows[2], [source], {(2, 1): {lines[1]}}
        )
        with story._database(self.work, write=True) as db:
            story.revise_draft(self.work, db, retelling, "approve", citations=proof)
            story._change_status(self.work, db, "approve", [retelling], actor="ai")
            story._changed(db)
        self.assertEqual(self.organize(FakeClient([answer(retelling)]))["merged"], 1)
        after = self.snapshot()["items"]
        self.assertEqual(after[second]["operation"], "create")
        self.assertEqual(after[retelling]["target_id"], second)

    def test_edited_human_wording_remains_protected(self):
        self.member(1)
        other = self.member(2)
        story.update(
            self.work,
            {
                "version": story.book(self.work)["version"],
                "action": "edit",
                "id": other,
                "changes": {"value": "艾薇儿用夏尔大人这一尊称。"},
                "chapter_version": storage.version(self.work, 2),
            },
        )
        self.human("approve", other)
        self.assertEqual(story_organize.plan(self.work)["count"], 0)

    def test_stale_estimate_and_inflight_changes(self):
        self.member(1)
        other = self.member(2)
        stale = story_organize.plan(self.work)["version"]
        self.member(3, topic="无关")
        client = FakeClient([answer(other)])
        with self.assertRaises(storage.Conflict):
            self.organize(client, version=stale)
        self.assertEqual(client.chat.completions.calls, [])

        def edit(*args):
            self.chapter(2, "正文改动。")
            return {other}

        before = self.raw()
        with (
            patch.object(story_organize, "_ask", side_effect=edit),
            self.assertRaises(storage.Conflict),
        ):
            self.organize(client)
        self.assertEqual(self.raw(), before)

    def test_invalid_replies_cannot_link_to_arbitrary_records(self):
        anchor = self.member(1)
        other = self.member(2)
        before = self.raw()
        for reply in [
            answer(anchor),
            answer(),
            answer(other, other),
            answer(other, decision="update"),
            FakeResponse(
                json.dumps(
                    {
                        "decisions": [
                            {"id": other, "decision": "merge", "target_id": anchor}
                        ]
                    }
                )
            ),
            RuntimeError("secret-api-key"),
        ]:
            with self.assertRaises(memory.MemoryInputError) as caught:
                self.organize(FakeClient([reply]))
            self.assertNotIn("secret-api-key", str(caught.exception))
            self.assertEqual(before, self.raw())

    def test_undo_is_atomic_even_if_second_row_was_changed(self):
        self.member(1)
        a = self.member(2)
        b = self.member(3)
        result = self.organize(FakeClient([answer(a, b)]))
        self.human("restore", a)
        self.human("approve", a)
        before = self.raw()
        with self.assertRaises(storage.Conflict):
            self.undo(result["batch_id"])
        self.assertEqual(self.raw(), before)
        self.assertFalse(self.snapshot()["review_batches"][0]["undone"])

    def test_failure_in_last_batch_prevents_partial_publication(self):
        self.member(1)
        later = [self.member(i) for i in range(2, 12)]
        client = FakeClient([answer(*later[:8]), RuntimeError("secret")])
        plan = story_organize.plan(self.work)
        self.assertEqual(plan["calls"], 2)
        before = self.raw()
        with self.assertRaises(memory.MemoryInputError):
            self.organize(client)
        self.assertEqual(self.raw(), before)
        stats = self.organize(FakeClient([answer(*later[:8]), answer(*later[8:])]))
        self.assertEqual(stats["merged"], 10)

    def test_same_chapter_duplicates_consolidate_onto_first_source(self):
        lines = [f"艾薇儿第{i}次喊夏尔大人。" for i in (1, 2, 3)]
        self.chapter(1, "\n".join(lines))
        first, second, last = self.add(
            *[
                {
                    "subject": "艾薇儿",
                    "object": "夏尔",
                    "kind": "relationship",
                    "topic": "称呼",
                    "value": "艾薇儿称夏尔为夏尔大人。",
                    "quote": line,
                    "chapter": 1,
                    "paragraph": pos,
                }
                for pos, line in enumerate(lines, 1)
            ]
        )
        self.human("approve", first, second, last)
        result = self.organize(FakeClient([answer(second, last)]))
        self.assertEqual(result["merged"], 2)
        self.assertEqual(self.snapshot()["items"][last]["target_id"], first)

    def test_prior_ai_correction_and_its_undo_survive_consolidation(self):
        key = self.member(2, value="艾薇儿称夏尔为少爷。", status="")
        old = self.raw()
        decision = {
            "id": key,
            "decision": "correct",
            "value": "艾薇儿称呼夏尔为夏尔大人。",
            "reason": "原文有直接称呼",
            "basis": "direct",
            "evidence": "quote",
        }
        result = self.review(
            "full", ids=[key], reply=lambda *a, **k: {"reviews": [decision]}
        )
        self.assertEqual(result["corrected"], 1)
        self.member(1)
        corrected = self.raw()
        cleanup = self.organize(FakeClient([answer(key)]))
        self.assertEqual(cleanup["merged"], 1)
        self.undo(cleanup["batch_id"])
        self.assertEqual(self.raw(), corrected)
        self.assertEqual(self.snapshot()["items"][key]["review"]["decision"], "correct")
        self.undo(result["batch_id"])
        self.assertIn(old[0][0], self.raw()[0])
        self.assertFalse(self.raw()[1])

    def test_a_change_and_a_return_to_the_old_name_are_two_transitions(self):
        original = self.member(1)
        change = self.member(2, label="陛下", operation="update", target_id=original)
        restored = self.member(3)
        evidence = self.member(4)
        client = FakeClient(
            [
                FakeResponse(
                    json.dumps(
                        {
                            "decisions": [
                                {"id": restored, "decision": "keep"},
                                {"id": evidence, "decision": "merge"},
                            ]
                        }
                    )
                )
            ]
        )
        stats = self.organize(client)
        self.assertEqual((stats["merged"], stats["kept"]), (1, 1))
        pairs = json.loads(client.chat.completions.calls[0]["messages"][-1]["content"])[
            "pairs"
        ]
        self.assertEqual([pair["base"]["id"] for pair in pairs], [change, restored])
        self.assertEqual(self.snapshot()["items"][evidence]["target_id"], restored)

    def test_successor_blocks_undo_but_an_unrelated_book_edit_does_not(self):
        first = self.member(1)
        other = self.member(2)
        stats = self.organize(FakeClient([answer(other)]))
        self.member(3, topic="出身")
        self.undo(stats["batch_id"])
        stats = self.organize(FakeClient([answer(other)]))
        self.member(4, label="陛下", operation="update", target_id=first)
        with self.assertRaises(storage.Conflict):
            self.undo(stats["batch_id"])
        self.assertEqual(self.snapshot()["items"][other]["operation"], "merge")
