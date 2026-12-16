"""A later independent citation may settle a hint without backdating it."""

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace
from test_story_review import fact

from novelkit import story, story_clues, story_review, story_tools

HINT = "据说九爷是船主的女儿。"
PROOF = "九爷果然是船主的女儿。"


class ClueLinks(Workspace):
    def add(self, n, quote, **kwargs):
        self.chapter(n, quote)
        ids = []
        story.add_drafts(
            self.work,
            [fact(quote, chapter=n, **{"kind": "identity", **kwargs})],
            inserted_ids=ids,
        )
        return ids[0]

    def human(self, key, action):
        story.update(
            self.work,
            {
                "version": story.book(self.work)["version"],
                "action": action,
                "ids": [key],
            },
        )

    def offered(self, key):
        with story._database(self.work) as db:
            item = next(row for row in story._items(db) if row["id"] == key)
            return item, {
                "earlier_clues": story_clues.candidates(self.work, db, [item])[key]
            }

    def prepare(self):
        early = self.add(0, HINT)
        late = self.add(3, PROOF)
        item, context = self.offered(late)
        self.assertEqual([c["id"] for c in context["earlier_clues"]], [early])
        verdict = story_review.Verdict(
            action="approve",
            reason="后文已证实",
            basis="verified",
            target="",
            value="",
            evidence="quote",
            confirms_id=early,
        )
        reply = {
            "reviews": [
                {
                    "id": late,
                    "decision": "approve",
                    "basis": "direct",
                    "evidence": "quote",
                    "reason": "叙述者明确证实",
                }
            ]
        }
        with patch.object(story_tools, "invoke", return_value=reply):
            batch = story_review.run(
                self.work, object(), "review-model", mode="full", ids=[late]
            )
        self.assertEqual(batch["approved"], 1)
        return batch["batch_id"], item, context, verdict

    def test_read_only_legacy_no_schema_or_status_rewrite(self):
        with story._database(self.work) as db:
            self.assertEqual(story_clues.active(self.work, db), {})
        self.assertFalse((self.work / story.FILE).exists())
        early = self.add(1, HINT)
        late = self.add(2, PROOF)
        with story._database(self.work, write=True) as db:
            db.execute("DROP TABLE fact_history")
        data = (self.work / story.FILE).read_bytes()
        _, context = self.offered(late)
        self.assertEqual(context["earlier_clues"][0]["id"], early)
        self.assertEqual(data, (self.work / story.FILE).read_bytes())

    def test_excludes_changed_private_expired_manual_and_incompatible_hints(self):
        valid = self.add(1, HINT)
        self.add(2, HINT, known_by=["阿九"])
        self.add(3, HINT, known_from=4)
        self.add(4, HINT, until=5)
        self.add(5, HINT, revealed=20)
        self.add(6, HINT, topic="职业")
        self.add(7, HINT, kind="event")
        self.add(8, HINT)
        self.chapter(8, "修改过的句子")
        manual = self.add(9, HINT)
        self.human(manual, "reject")
        self.human(manual, "restore")
        self.add(10, PROOF)  # Repeated paragraph, no independent evidence.
        self.add(11, HINT, subject="船主")
        self.add(13, HINT)
        late = self.add(12, PROOF)
        _, context = self.offered(late)
        self.assertEqual([c["id"] for c in context["earlier_clues"]], [valid])
        self.chapter(12, "失效的原文")
        self.assertFalse(self.offered(late)[1]["earlier_clues"])

    def test_limit_and_relevance(self):
        match = self.add(1, HINT, value="九爷是船主的女儿")
        for n in range(2, 8):
            self.add(n, f"九爷或许是第{n}任舵手。")
        later = self.add(8, PROOF, value="九爷是船主的女儿")
        _, context = self.offered(later)
        clues = context["earlier_clues"]
        self.assertEqual(len(clues), 3)
        self.assertEqual(clues[0]["id"], match)
        self.assertEqual(
            set(clues[0]), {"id", "chapter", "paragraph", "quote", "value"}
        )

    def test_event_candidates_share_more_than_name_and_only_sent_sources_are_tracked(
        self,
    ):
        early = self.add(1, "听说九爷在暗礁附近找到了一艘沉船。", kind="event")
        self.add(2, "有人看见九爷沿着小路回乡。", kind="event")
        late = self.add(3, "九爷确实发现了那艘沉船。", kind="event")
        sources = {}
        with story._database(self.work) as db:
            rows = {r["id"]: r for r in story._items(db)}
            clues = story_clues.candidates(self.work, db, [rows[late]], sources=sources)
        self.assertEqual([c["id"] for c in clues[late]], [early])
        self.assertEqual(sources, {early: rows[early]})

    def test_long_quotes_preserve_the_per_draft_budget(self):
        for number in range(1, 5):
            self.add(number, HINT + "很" * 210)
        late = self.add(5, PROOF)
        _, context = self.offered(late)
        offered = context["earlier_clues"]
        self.assertEqual(len(offered), 1)
        self.assertLessEqual(
            len(json.dumps(offered, ensure_ascii=False, separators=(",", ":"))), 750
        )

    def test_requires_specific_authority_and_live_evidence(self):
        batch, item, context, v = self.prepare()
        with story._database(self.work, write=True) as db:
            for change in (
                {"confirms_id": "not-offered"},
                {"action": "pending"},
                {"basis": "uncertain"},
                {"basis": ""},
                {"value": "替换陈述"},
                {"target": item["id"]},
                {"evidence": ""},
                {"evidence": "九爷"},
                {"evidence": "错误引句"},
            ):
                verdict = replace(v, **change)
                self.assertFalse(
                    story_clues.confirm(self.work, db, batch, item, context, verdict)
                )
            self.assertFalse(
                story_clues.confirm(self.work, db, "wrong-batch", item, context, v)
            )
            self.chapter(0, "线索已改")
            self.assertFalse(
                story_clues.confirm(self.work, db, batch, item, context, v)
            )
            self.assertFalse(story_clues.active(self.work, db))
        self.chapter(0, HINT)
        self.human(v.confirms_id, "reject")
        self.human(v.confirms_id, "restore")
        with story._database(self.work, write=True) as db:
            self.assertFalse(
                story_clues.confirm(self.work, db, batch, item, context, v)
            )

    def test_exposes_both_citations_only_from_later_chapter_and_undo(self):
        batch, item, context, v = self.prepare()
        early, late = v.confirms_id, item["id"]
        v = replace(v, evidence="船主的女儿")
        with story._database(self.work, write=True) as db:
            raw = db.execute("SELECT * FROM facts WHERE id=?", (early,)).fetchone()
            self.assertTrue(story_clues.confirm(self.work, db, batch, item, context, v))
            self.assertFalse(
                story_clues.confirm(self.work, db, batch, item, context, v)
            )
            self.assertEqual(
                raw, db.execute("SELECT * FROM facts WHERE id=?", (early,)).fetchone()
            )
            self.assertFalse(story_clues.active(self.work, db, through=2))
            self.assertEqual(
                story_clues.active(self.work, db, through=3), {early: late}
            )
            all_items = story._items(db)
            story_clues.attach(self.work, db, all_items)
            by_id = {r["id"]: r for r in all_items}
            self.assertEqual(by_id[early]["status"], "pending")
            self.assertEqual(by_id[early]["resolved_by"]["quote"], PROOF)
            self.assertEqual(by_id[late]["corroborates"]["quote"], HINT)
        self.assertFalse(story.select(self.work, 2, "九爷", "", []))
        facts = story.select(self.work, 3, "九爷", "", [])
        self.assertEqual([r["id"] for r in facts], [late])
        self.assertNotIn("corroborates", facts[0])
        next_id = self.add(4, "九爷是船主的亲女儿。")
        self.assertFalse(self.offered(next_id)[1]["earlier_clues"])
        story.update(
            self.work,
            {
                "action": "undo_review",
                "version": story.book(self.work)["version"],
                "batch_id": batch,
            },
        )
        with story._database(self.work) as db:
            self.assertFalse(story_clues.active(self.work, db))
        self.assertEqual(self.offered(late)[1], context)

    def test_edit_or_human_reapproval_deactivates_link(self):
        batch, item, context, v = self.prepare()
        with story._database(self.work, write=True) as db:
            self.assertTrue(story_clues.confirm(self.work, db, batch, item, context, v))
        for chapter, source in ((0, HINT), (3, PROOF)):
            self.chapter(chapter, "依据已失效")
            with story._database(self.work) as db:
                self.assertFalse(story_clues.active(self.work, db))
            self.chapter(chapter, source)
        self.human(item["id"], "restore")
        self.human(item["id"], "approve")
        with story._database(self.work) as db:
            self.assertFalse(story_clues.active(self.work, db))

    def test_smart_review_resolves_same_node_without_changing_prior_pending_decision(
        self,
    ):
        early = self.add(0, HINT)
        late = self.add(3, PROOF)
        requests = []

        def reviewer(_, __, ___, user, **kwargs):
            (draft,) = json.loads(user)["drafts"]
            requests.append(draft)
            if draft["id"] == early:
                result = {
                    "decision": "pending",
                    "basis": "uncertain",
                    "reason": "传言未证实",
                }
            else:
                result = {
                    "decision": "approve",
                    "basis": "direct",
                    "evidence": "quote",
                    "reason": "独立叙述证实",
                    "confirms_id": early,
                }
            return {"reviews": [{"id": draft["id"], **result}]}

        def review(key):
            return story_review.run(
                self.work, object(), "review-model", mode="smart", ids=[key]
            )

        with patch.object(story_tools, "invoke", side_effect=reviewer):
            initial = review(early)
            self.assertEqual(initial["pending"], 1)
            later = review(late)
        self.assertEqual(later["approved"], 1)
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[1]["earlier_clues"][0]["quote"], HINT)
        self.assertEqual(requests[1]["earlier_clues"][0]["id"], early)
        book = story.book(self.work)
        rows = {i["id"]: i for i in book["items"]}
        self.assertEqual(rows[early]["status"], "pending")
        self.assertEqual(rows[early]["review"]["batch_id"], initial["batch_id"])
        self.assertEqual(rows[early]["resolved_by"]["id"], late)
        self.assertEqual(rows[late]["corroborates"]["id"], early)
        self.assertEqual(
            story_review.plan(self.work, mode="smart", force=True)["count"], 0
        )
        self.assertEqual(
            [i["id"] for i in story_tools.Index(self.work, 2).rows], [early]
        )
        self.assertEqual(
            [i["id"] for i in story_tools.Index(self.work, 4).rows], [late]
        )

        reverted = story.update(
            self.work,
            {
                "version": book["version"],
                "action": "undo_review",
                "batch_id": later["batch_id"],
            },
        )
        rows = {i["id"]: i for i in reverted["items"]}
        self.assertNotIn("resolved_by", rows[early])
        self.assertNotIn("corroborates", rows[late])
        self.assertEqual(rows[early]["review"]["batch_id"], initial["batch_id"])
        self.assertEqual(
            story_review.plan(self.work, mode="smart", force=True)["count"], 2
        )
        self.assertEqual(story_review.plan(self.work, mode="smart")["count"], 1)

    def test_human_rejection_during_review_refreshes_later_draft_only(self):
        early = self.add(1, HINT)
        late = self.add(2, PROOF)
        seen = []

        def decide(_, __, ___, user, **kwargs):
            (draft,) = json.loads(user)["drafts"]
            seen.append([c["id"] for c in draft.get("earlier_clues", [])])
            if len(seen) == 1:
                self.human(early, "reject")
            # Even a stale approval on the retry cannot revive the rejected hint.
            return {
                "reviews": [
                    {
                        "id": late,
                        "decision": "approve",
                        "reason": "后文明确记载",
                        "basis": "direct",
                        "evidence": "quote",
                        "confirms_id": early,
                    }
                ]
            }

        with patch.object(story_tools, "invoke", side_effect=decide):
            reviewed = story_review.run(
                self.work, object(), "review-model", mode="full", ids=[late]
            )
        self.assertEqual(seen, [[early], []])
        self.assertEqual(reviewed["approved"], 1)
        rows = {i["id"]: i for i in story.book(self.work)["items"]}
        self.assertEqual(rows[early]["status"], "rejected")
        self.assertNotIn("corroborates", rows[late])


if __name__ == "__main__":
    unittest.main()
