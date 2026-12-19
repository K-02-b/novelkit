"""Integration tests using a local book and a fake translation endpoint."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from test_continuity import Workspace, response

from novelkit import context, memory, planning, storage, story
from webpanel.services import continuity


class PlanFixture(Workspace):
    def save(self, *, approve=True, **changes):
        planning.update(
            self.work,
            {
                "version": planning.book(self.work)["version"],
                "action": "save",
                "kind": self.kind,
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


class PlanningContext(PlanFixture):
    kind = "character"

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
        self.assertFalse(preview["cards"])
        self.assertFalse(preview["matches"])
        self.assertTrue(preview["warnings"])
        self.assertEqual(len(memory.load(self.work)["cards"]), 2)

    def test_no_memory_protects_character_and_preserves_past_rag(self):
        self.chapter(1, "摆渡人撑船。", "The ferrier steered.")
        self.card(name="林舟", aliases=[], facts="林舟是水手。")
        self.save()
        engine = self.engine(
            [
                response(terms=["摆渡人"]),
                response(translated_content="The Ferrier waved to Lin Zhou."),
            ],
            "--no-memory",
            "--future",
            "-1",
            "--rag",
            n=2,
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        user = engine.client.chat.completions.calls[-1]["messages"][1]["content"]
        self.assertIn("摆渡人撑船", user)
        for hidden in ("<book_memory>", "林舟是水手", "此人只称", "岚音", "<future"):
            self.assertNotIn(hidden, user)
        self.assertFalse(
            memory.select(self.work, 4, self.later, enabled=False).protected
        )

    def test_no_memory_allows_future_preview_for_unrelated_passages(self):
        self.save()
        self.chapter(3, "林舟归来。")
        body = {"scope": "future", "keyword": "林舟", "no_memory": True}
        body["chapter_version"] = storage.version(self.work, 2)
        self.assertFalse(continuity.preview(self.work, 2, body)["matches"])
        self.chapter(2, "林舟乘船。")
        body["chapter_version"] = storage.version(self.work, 2)
        self.assertIn("林舟归来", continuity.preview(self.work, 2, body)["rendered"])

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
        disabled, nearby = context.partial_context(
            self.work, 2, rows[2]["zh"], SimpleNamespace(no_memory=True), rows, [3]
        )
        self.assertTrue(disabled.protected)
        self.assertFalse(disabled.block)
        self.assertIn("起风了", nearby)
        self.assertNotIn("Spoiler", nearby)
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

    def test_no_memory_targeted_retry_omits_later_rows_at_paragraph_reveal(self):
        self.chapter(2, self.source + "\n" + self.later)
        self.save(
            revealed_at=2,
            evidence=[{"chapter": 2, "paragraph": 2, "quote": self.later}],
            rules=[{"start": 2, "start_paragraph": 2, "instruction": "可用 her"}],
        )
        engine = self.engine(
            [
                response(translated_content=["Someone waved.", "It was Lanyin."]),
                response(decision="revise", rows=[1], feedback="修复称呼。"),
                response(translations=[{"row": 1, "text": "The Ferrier waved."}]),
            ],
            "--no-memory",
            "--refine",
            n=2,
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        calls = engine.client.chat.completions.calls
        self.assertEqual(len(calls), 3)
        for hidden in ("岚音", "Lanyin", "可用 her", "<book_memory>"):
            self.assertNotIn(hidden, calls[-1]["messages"][1]["content"])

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


class TermDirections(PlanFixture):
    kind = "term"

    def setUp(self):
        super().setUp()
        self.source = "圣石发亮了。"
        self.chapter(2, self.source)
        self.chapter(4, "圣石是龙的心脏。")
        self.record = {
            "entity": "圣石",
            "truth": "龙的心脏",
            "revealed_at": 4,
            "evidence": [{"chapter": 4, "paragraph": 1, "quote": "圣石是龙的心脏。"}],
            "alternatives": [{"translation": "Ruby", "reason": "备选理由"}],
            "rules": [
                {
                    "start": 1,
                    "end": 3,
                    "translation": "Relic",
                    "instruction": "首字母大写",
                },
                {"start": 4, "translation": "Dragonheart"},
            ],
        }

    def test_temporary_name_only_in_its_chapters_and_not_saved_as_a_new_term(self):
        self.save()
        engine = self.engine(
            [
                response(
                    translated_content="The Relic glowed.",
                    new_fixed_terms={"圣石": "Relic"},
                )
            ],
            "--future",
            "-1",
            "--rag",
            "--no-rag-ask",
            n=2,
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        system, user = engine.client.chat.completions.calls[0]["messages"]
        self.assertIn("Relic", system["content"])
        self.assertIn("译作 Relic。首字母大写", user["content"])
        for hidden in ("Dragonheart", "龙的心脏", "Ruby", "备选理由", "<future"):
            self.assertNotIn(hidden, system["content"] + user["content"])
        self.assertNotIn("圣石", engine.store.chapter(2)["fixed_terms"])
        self.assertIn("Dragonheart", memory.select(self.work, 4, self.source).block)
        self.assertNotIn("Relic", memory.select(self.work, 4, self.source).block)

    def test_contextual_preview_and_manual_lock_supersedes_plan(self):
        self.save(context="圣物")
        body = {"chapter_version": storage.version(self.work, 2), "scope": "all"}
        preview = continuity.preview(self.work, 2, body)
        self.assertEqual(
            preview["planning"],
            [
                {
                    "entity": "圣石",
                    "instruction": "译作 Relic。首字母大写",
                    "scene": "圣物",
                }
            ],
        )
        self.assertFalse(any(item["snippets"] for item in preview["matches"]))
        self.assertFalse(
            continuity.preview(self.work, 2, dict(body, keyword="圣石"))["matches"]
        )
        (self.work / "glossary.json").write_text(
            json.dumps({"contextual_terms": {"圣石": {"圣物": "Stone"}}}),
            encoding="utf-8",
        )
        self.assertFalse(continuity.preview(self.work, 2, body)["planning"])

    def test_no_memory_keeps_formal_terms_and_hides_their_future_sources(self):
        self.save()
        engine = self.engine(
            [response(translated_content="The Relic glowed.")],
            "--no-memory",
            "--future",
            "-1",
            "--rag",
            "--no-rag-ask",
            n=2,
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        system, user = engine.client.chat.completions.calls[0]["messages"]
        self.assertIn("Relic", system["content"])
        for hidden in ("book_memory", "首字母大写", "龙的心脏", "<future"):
            self.assertNotIn(hidden, user["content"])

    def test_changed_authority_during_request_preserves_model_result(self):
        self.save()
        engine = self.engine([response(translated_content="The Relic glowed.")], n=2)
        original = engine._invoke

        def receive(*args, **kwargs):
            result = original(*args, **kwargs)
            (self.work / "glossary_1.json").write_text("{", encoding="utf-8")
            return result

        with (
            patch.object(engine, "_invoke", side_effect=receive),
            self.assertRaisesRegex(storage.Conflict, "无法解析"),
        ):
            engine.translate_chapter(2)
        self.assertFalse((self.work / "2_translated.txt").exists())
        drafts = list((self.work.parent / ".pending").glob("*.txt"))
        self.assertEqual([p.read_text() for p in drafts], ["The Relic glowed."])
        preview = continuity.insights(
            self.work,
            2,
            {"rows": [{"zh": self.source}], "has_translated": False},
            storage.version(self.work, 2),
        )
        self.assertIn("无法解析", preview["warning"])
