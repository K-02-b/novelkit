"""Integration tests using a local book and a fake translation endpoint."""

from types import SimpleNamespace
from unittest.mock import patch

from test_continuity import Workspace, response

from novelkit import context, memory, planning, storage, story
from webpanel.services import continuity


class PlanningContext(Workspace):
    def setUp(self):
        super().setUp()
        self.source = "摆渡人向林舟挥手。"
        self.later = "摆渡人正是岚音，回声躯壳已凝实。"
        self.chapter(2, self.source)
        self.chapter(4, self.later)
        self.record = {
            "entity": "岚音",
            "aliases": ["摆渡人"],
            "attribute": "回声躯壳",
            "truth": "躯壳已凝实",
            "reason": "原作隐藏称呼",
            "established_from": 1,
            "revealed_at": 4,
            "evidence": [{"chapter": 4, "paragraph": 1, "quote": self.later}],
            "rules": [
                {
                    "start": 1,
                    "end": 3,
                    "instruction": "此人只称 the Ferrier",
                    "scene": "在船上",
                },
                {"start": 4, "instruction": "可用 her"},
            ],
        }

    def save(self, *, approve=True, **changes):
        planning.update(
            self.work,
            {
                "version": planning.book(self.work)["version"],
                "action": "save",
                "kind": "character",
                "item": {**self.record, **changes},
            },
        )
        book = planning.book(self.work)
        if approve:
            planning.update(
                self.work,
                {
                    "version": book["version"],
                    "id": book["items"][0]["id"],
                    "action": "approve",
                },
            )
        return book

    def test_only_approved_fresh_instructions_never_future_evidence(self):
        pending = self.save(approve=False)
        self.assertFalse(memory.select(self.work, 2, self.source).block)
        planning.update(
            self.work,
            {
                "version": pending["version"],
                "id": pending["items"][0]["id"],
                "action": "approve",
            },
        )
        self.assertFalse(memory.select(self.work, 2, "林舟").planning)
        self.assertIn("可用 her", memory.select(self.work, 4, self.later).block)
        engine = self.engine(
            [response(translated_content="The Ferrier waved to Lin Zhou.")],
            "--rag",
            "--rag-scope",
            "all",
            "--future",
            "-1",
            "--no-rag-ask",
            n=2,
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        system, user = engine.client.chat.completions.calls[0]["messages"]
        self.assertIn("明确指向该对象", system["content"])
        self.assertIn("此人只称 the Ferrier", user["content"])
        self.assertIn("在船上", user["content"])
        for hidden in ("岚音", "躯壳", "原作隐藏称呼", "可用 her", "<future"):
            self.assertNotIn(hidden, user["content"] + system["content"])
        self.chapter(4, "该段已改。")
        self.assertFalse(memory.select(self.work, 2, self.source).block)

    def test_preview_and_existing_cards(self):
        self.card(name="岚音", aliases=["摆渡人"])
        self.card(name="林舟", aliases=[], pronouns="he/him")
        self.save(aliases=[])
        body = {
            "chapter_version": storage.version(self.work, 2),
            "scope": "all",
            "keyword": "摆渡人",
        }
        preview = continuity.preview(self.work, 2, body)
        self.assertEqual([c["name"] for c in preview["cards"]], ["林舟"])
        self.assertEqual(preview["planning"][0]["entity"], "摆渡人")
        self.assertFalse(preview["matches"])
        self.assertTrue(preview["warnings"])
        preview = continuity.preview(self.work, 2, dict(body, no_memory=True))
        self.assertFalse(preview["planning"])
        self.assertTrue(preview["matches"])
        self.assertEqual(len(memory.load(self.work)["cards"]), 2)

    def test_hidden_alias_does_not_recall_the_owners_older_identity(self):
        self.chapter(1, "岚音是女巫。\n林舟是水手。")
        self.card(name="岚音", aliases=["摆渡人"])
        story.add_drafts(
            self.work,
            [
                {
                    "kind": "identity",
                    "subject": name,
                    "value": role,
                    "chapter": 1,
                    "paragraph": index,
                    "quote": f"{name}是{role}。",
                }
                for index, (name, role) in enumerate(
                    [("岚音", "女巫"), ("林舟", "水手")], 1
                )
            ],
        )
        book = story.book(self.work)
        story.update(
            self.work,
            {
                "action": "approve",
                "version": book["version"],
                "ids": [entry["id"] for entry in book["items"]],
            },
        )
        self.assertIn("女巫", memory.select(self.work, 2, self.source).block)
        self.save(aliases=[])
        early = memory.select(self.work, 2, self.source)
        self.assertIn("the Ferrier", early.block)
        self.assertNotIn("岚音", early.block)
        self.assertNotIn("女巫", early.block)
        self.assertEqual([fact["value"] for fact in early.facts], ["水手"])
        self.assertIn("女巫", memory.select(self.work, 4, self.later).block)

    def test_scoped_original_paragraphs_survive_alignment_and_keyword_filter(self):
        self.save(
            rules=[
                {
                    "start": 2,
                    "end": 2,
                    "start_paragraph": 3,
                    "end_paragraph": 3,
                    "viewpoint": "林舟",
                    "instruction": "只用头衔",
                }
            ]
        )
        rows = [
            {"zh": "起风了。", "zh_parts": ["起风了。"], "en": "Wind."},
            {"zh": None, "zh_parts": [], "en": "Fast."},
            {
                "zh": "船上。\n摆渡人笑了。",
                "zh_parts": ["船上。", "摆渡人笑了。"],
                "en": "A smile.",
            },
            {"zh": self.later, "zh_parts": [self.later], "en": "Spoiler."},
        ]
        source = "\n".join(row["zh"] for row in rows if row["zh"])
        self.chapter(2, source)
        self.assertFalse(memory.select(self.work, 2, source).planning)
        story.update(
            self.work,
            {
                "version": story.book(self.work)["version"],
                "action": "settings",
                "viewpoint": "林舟",
            },
        )
        chosen, nearby = context.partial_context(
            self.work, 2, rows[2]["zh"], SimpleNamespace(neighbors=2), rows, [3]
        )
        self.assertEqual(chosen.planning[0]["paragraphs"], "第 3 行内第 2 段")
        self.assertNotIn("Spoiler", nearby)
        self.assertNotIn("躯壳", chosen.block)
        preview = continuity.preview(
            self.work,
            2,
            {
                "chapter_version": storage.version(self.work, 2),
                "keyword": "摆渡人",
            },
        )
        self.assertEqual(preview["planning"][0]["paragraphs"], "第 3 段")
        chosen, _ = context.partial_context(
            self.work, 2, self.later, SimpleNamespace(neighbors=0), rows, [4]
        )
        self.assertFalse(chosen.planning)

    def test_review_and_targeted_retry_reselect_direction_for_edited_row(self):
        self.chapter(2, self.source + "\n摆渡人下了船。")
        self.save(
            rules=[
                {
                    "start": 2,
                    "end": 2,
                    "end_paragraph": 1,
                    "instruction": "称 the Ferrier",
                },
                {"start": 2, "start_paragraph": 2, "instruction": "称 the Traveler"},
            ]
        )
        engine = self.engine(
            [
                response(translated_content=["Someone waved.", "The Traveler left."]),
                response(decision="revise", rows=[1], feedback="修复称呼。"),
                response(translations=[{"row": 1, "text": "The Ferrier waved."}]),
            ],
            "--refine",
            n=2,
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        first, review, retry = [
            c["messages"] for c in engine.client.chat.completions.calls
        ]
        self.assertIn("第 1 段", first[1]["content"])
        self.assertIn("称 the Traveler", review[1]["content"])
        self.assertIn("称 the Ferrier", retry[1]["content"])
        self.assertNotIn("the Traveler", retry[1]["content"])

    def test_withdrawn_plan_during_translation_keeps_result_pending(self):
        self.save()
        engine = self.engine([response(translated_content="The Ferrier waved.")], n=2)
        original = engine._invoke

        def withdraw(*args, **kwargs):
            result = original(*args, **kwargs)
            self.chapter(4, "原文已改。")
            return result

        with (
            patch.object(engine, "_invoke", side_effect=withdraw),
            self.assertRaises(storage.Conflict),
        ):
            engine.translate_chapter(2)
        self.assertFalse((self.work / "2_translated.txt").exists())
