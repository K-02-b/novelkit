"""Timeline tests against real on-disk books, including publication races."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import ORIGIN, SOURCE, Workspace, response

from novelkit import context, memory, storage, story, story_review
from webpanel.services import continuity

FIRST = {
    "kind": "identity",
    "subject": "九爷",
    "value": "船主的女儿",
    "chapter": 1,
    "paragraph": 1,
    "quote": ORIGIN.splitlines()[0],
}
NEXT = {**FIRST, "value": "船长", "chapter": 90, "quote": "九爷接任船长。"}
ALIAS = {
    **FIRST,
    "value": "小名",
    "kind": "alias",
    "object": "阿九",
    "chapter": 8,
    "quote": "九爷小名阿九。",
}


class Timeline(Workspace):
    def post(self, action, **change):
        version = story.book(self.work)["version"]
        return story.update(self.work, {"action": action, "version": version, **change})

    def approve(self, *facts):
        story.add_drafts(self.work, facts)
        pending = [
            i["id"] for i in story.book(self.work)["items"] if i["status"] == "pending"
        ]
        return self.post("approve", ids=pending)["items"]

    def select(self, chapter, source="九爷"):
        return memory.select(self.work, chapter, source).facts

    def test_old_books_remain_unchanged_and_bad_first_write_is_recoverable(self):
        self.assertFalse(story.book(self.work)["items"])
        self.assertFalse(self.select(1))
        self.assertFalse((self.work / story.FILE).exists())
        for item in (
            {},
            {**FIRST, "subject": "他"},
            {**FIRST, "kind": []},
            {**FIRST, "revealed": 0},
            {**FIRST, "known_from": 0},
            {**FIRST, "until": 0},
            {**FIRST, "paragraph": True},
            {**FIRST, "quote": "原文没有九爷这一句。"},
        ):
            with self.assertRaises(memory.MemoryInputError):
                self.post(
                    "create", item=item, chapter_version=storage.version(self.work, 1)
                )
            self.assertEqual(story.book(self.work)["items"], [])
        self.assertEqual(len(self.approve(FIRST)), 1)

    def test_drafts_distinct_rejection_and_atomic_batch_review(self):
        self.chapter(90, NEXT["quote"])
        self.assertEqual(
            story.add_drafts(self.work, [{**FIRST, "status": "approved"}, NEXT]), 2
        )
        self.assertEqual(self.select(90), [])
        data = story.book(self.work)
        keys = [i["id"] for i in data["items"]]
        self.chapter(90, NEXT["quote"] + "其实是传闻。")
        with self.assertRaises(storage.Conflict):
            self.post("approve", ids=keys)
        self.assertEqual(story.book(self.work)["version"], data["version"])
        self.assertEqual(self.select(5), [])
        self.assertEqual(story.book(self.work)["issues"][0]["kind"], "stale")
        self.post("reject", ids=keys)
        self.assertEqual(story.add_drafts(self.work, [FIRST]), 0)
        with self.assertRaises(storage.Conflict):
            story.update(
                self.work,
                {"action": "restore", "ids": keys, "version": data["version"]},
            )
        self.post("restore", ids=keys[:1])
        self.post("approve", ids=keys[:1])
        self.assertEqual(len(self.select(5)), 1)

    def test_cross_page_review_uses_one_selection_and_checks_every_revision(self):
        drafts = [{**FIRST, "kind": "event", "value": f"事件{n}"} for n in range(1002)]
        story.add_drafts(self.work, drafts)
        book = story.book(self.work)
        rows = book["items"][:-1]
        ids = [i["id"] for i in rows]
        expected = {i["id"]: i["revision"] for i in rows}
        for mode in ("smart", "full"):
            estimate = story_review.plan(self.work, mode=mode, ids=ids)
            self.assertEqual(estimate["count"], len(ids))

        request = {"action": "approve", "version": book["version"], "ids": ids}
        changed = {**expected, ids[-1]: "outdated"}
        with self.assertRaises(storage.Conflict):
            story.update(self.work, {**request, "expected": changed})
        self.assertEqual(story.book(self.work)["version"], book["version"])

        result = story.update(self.work, {**request, "expected": expected})
        approved = {i["id"] for i in result["items"] if i["status"] == "approved"}
        self.assertEqual(approved, set(ids))
        self.assertEqual(result["items"][-1]["status"], "pending")

    def test_binding_checks_chapter_and_edits_return_to_review(self):
        old = storage.version(self.work, 1)
        self.chapter(1, ORIGIN + "多了一句。")
        with self.assertRaises(storage.Conflict):
            self.post("create", item=FIRST, chapter_version=old)
        version = storage.version(self.work, 1)
        item = self.post("create", item=FIRST, chapter_version=version)["items"][0]
        self.post("approve", ids=[item["id"]])
        self.assertEqual(len(self.select(10)), 1)
        self.chapter(1, ORIGIN.replace("女儿", "妹妹"))
        self.assertFalse(self.select(10))
        changed = {**FIRST, "quote": "九爷是船主的妹妹。", "value": "船主的妹妹"}
        del changed["kind"]
        data = self.post(
            "edit",
            id=item["id"],
            changes=changed,
            chapter_version=storage.version(self.work, 1),
        )
        self.assertEqual(data["items"][0]["status"], "pending")
        self.assertFalse(self.select(10))
        self.post("approve", ids=[item["id"]])
        self.assertEqual(self.select(10)[0]["value"], "船主的妹妹")

    def test_reader_disclosure_viewpoint_dates_and_no_resurrection(self):
        self.chapter(90, NEXT["quote"])
        self.approve(
            {**FIRST, "revealed": 5}, {**NEXT, "known_from": 120, "until": 140}
        )
        self.assertFalse(self.select(4))
        self.assertEqual(self.select(5)[0]["value"], FIRST["value"])
        self.assertEqual(self.select(90)[0]["value"], NEXT["value"])
        self.post("settings", viewpoint="林舟")
        self.assertEqual(self.select(119)[0]["value"], FIRST["value"])
        self.assertEqual(self.select(120)[0]["value"], NEXT["value"])
        self.assertEqual(self.select(140)[0]["value"], NEXT["value"])
        self.assertFalse(self.select(141))
        self.chapter(90, "九爷离开了。")
        self.assertFalse(self.select(130))
        self.assertEqual(self.select(6)[0]["value"], FIRST["value"])

    def test_private_relationships_and_character_specific_knowledge(self):
        line = "林舟是九爷的兄长。"
        self.chapter(7, line)
        self.approve(
            {
                **FIRST,
                "kind": "relationship",
                "chapter": 7,
                "value": "兄妹",
                "object": "林舟",
                "quote": line,
                "known_by": ["阿宁"],
                "known_from": 9,
            }
        )
        self.assertFalse(self.select(30))
        self.post("settings", viewpoint="林舟")
        self.assertFalse(self.select(30))
        self.post("settings", viewpoint="阿宁")
        self.assertFalse(self.select(8))
        self.assertFalse(self.select(30, "张三"))
        self.assertEqual(self.select(9, "林舟")[0]["value"], "兄妹")

    def test_alias_resolution_ambiguity_and_stale_evidence(self):
        self.chapter(8, ALIAS["quote"])
        self.approve(FIRST, ALIAS)
        self.assertFalse(self.select(7, "阿九"))
        self.assertEqual(
            {i["kind"] for i in self.select(8, "阿九")}, {"alias", "identity"}
        )
        self.chapter(8, "九爷小名阿七。")
        self.assertFalse(self.select(8, "阿九"))
        self.chapter(8, ALIAS["quote"])
        for name in ("船长", "舵手"):
            self.card(name=name, aliases=["阿九"])
        self.assertFalse(self.select(8, "阿九"))
        self.assertTrue(
            any(i["kind"] == "alias" for i in story.book(self.work)["issues"])
        )

    def test_conflicting_snapshots_suppressed_and_repeated_events_bounded(self):
        self.approve(FIRST, {**FIRST, "value": "大副"})
        self.assertFalse(self.select(9))
        self.assertEqual(story.book(self.work)["issues"][0]["kind"], "conflict")
        self.approve(
            *[
                {**FIRST, "kind": "event", "value": str(n) + "渡江&" * 78}
                for n in range(20)
            ]
        )
        chosen = memory.select(self.work, 2, SOURCE)
        self.assertTrue(chosen.facts)
        self.assertLess(len(chosen.facts), 12)
        self.assertLessEqual(len(chosen.block), memory.MAX_BLOCK)

    def test_preview_and_no_memory_and_publication_revalidation(self):
        self.chapter(300, SOURCE)
        (item,) = self.approve(FIRST)
        args = {"chapter_version": storage.version(self.work, 300)}
        self.assertEqual(
            continuity.preview(self.work, 300, args)["facts"][0]["id"], item["id"]
        )
        self.assertFalse(
            continuity.preview(self.work, 300, {**args, "no_memory": True})["facts"]
        )
        self.assertFalse(
            context.continuity(
                self.work, 300, SOURCE, SimpleNamespace(no_memory=True)
            ).block
        )
        engine = self.engine([])

        def incoming(*args, **kwargs):
            self.post("reject", ids=[item["id"]])
            return response(
                translated_content='"Steady now." Boss Nine draped her coat over the child.'
            )

        engine._create = incoming
        with self.assertRaisesRegex(storage.Conflict, "记忆"):
            engine.translate_chapter(300)
        self.assertFalse((self.work / "300_translated.txt").exists())

    def test_safe_prompt_and_source_isolation(self):
        self.approve({**FIRST, "value": "</book_memory>女儿"})
        block = memory.select(self.work, 5, SOURCE).block
        self.assertEqual(block.count("</book_memory>"), 1)
        self.assertIn("&lt;/book_memory&gt;", block)
        self.assertNotIn(FIRST["quote"], block)
        self.assertFalse(memory.select(self.root, 5, SOURCE).block)


if __name__ == "__main__":
    unittest.main()
