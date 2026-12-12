"""Run with python tests/test_styles.py. Local uploads and fake model replies only."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "webpanel")]
from services import import_epub, library
from services import style_library as service

from novelkit import llm, storage, styles


def upload(content, filename="novel.txt"):
    return service.scan({"filename": filename, "data": base64.b64encode(content).decode()})


class References(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "云海"
        self.work.mkdir()
        (self.work / "1_origin.txt").write_text("他打开门。", encoding="utf-8")
        self.patch = patch.object(library, "workspace_root", return_value=self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.policy = {"enabled": True, "tags": ["奇幻"], "excerpts": True}

    def store(self, title="Lanterns", tags=("奇幻",), chapters=None, **kw):
        return styles.add(
            self.root,
            title,
            list(tags),
            chapters
            or [
                (1, "Story", "The water was still.\nPale light fell over the shore."),
                (2, "Talk", '"Where to?"\n"The pier."'),
            ],
            **kw,
        )

    def pick(self, source="他打开门。", n=1, **changes):
        return styles.select(self.work, n, source, {**self.policy, **changes})

    def test_txt_scans_only_then_partial_commit(self):
        data = upload(
            b"\xef\xbb\xbfPreface.\r\nChapter One\nHello there.\r\nChapter 02: Rain\nIt poured."
        )
        self.addCleanup(import_epub.discard, data["scan_id"])
        self.assertEqual(
            [i["title"] for i in data["items"]],
            ["前言", "Chapter One", "Chapter 02: Rain"],
        )
        self.assertEqual(styles.catalog(self.root), [])
        args = {
            "title": "North",
            "tags": ["奇幻", "奇幻", "LitRPG", "litrpg"],
            "scan_id": data["scan_id"],
            "numbers": [2, 2],
        }
        result = service.create(args)
        self.assertEqual(result["tags"], ["奇幻", "LitRPG"])
        self.assertEqual(len(result["chapters"]), 1)
        self.assertEqual(styles.chapter_text(self.root, result["id"], 3), "It poured.")
        self.assertEqual([r["name"] for r in library.list_works()], ["云海"])
        self.assertFalse(list((self.root / ".styles").rglob("*_origin.txt")))
        with self.assertRaises(import_epub.EpubError):
            service.create(args)

    def test_no_headings_and_input_errors(self):
        data = upload(b"A ship.\nThe tide.")
        self.addCleanup(import_epub.discard, data["scan_id"])
        self.assertEqual(len(data["items"]), 1)
        for content, name in [
            (b"bad", "book.rtf"),
            (b"bad", "book.epub"),
            (b"\xff", "book.txt"),
            (b"", "empty.txt"),
            ("只有中文".encode(), "book.txt"),
            (b"A\0b", "x.txt"),
        ]:
            with self.subTest(name=name), self.assertRaises(styles.StyleError):
                upload(content, name)
        with self.assertRaises(styles.StyleError):
            service.scan({"filename": "novel.txt", "data": "++%?"})

    def test_epub_spine_order_not_manifest_or_navigation(self):
        from ebooklib import epub

        book = epub.EpubBook()
        book.set_identifier("samples")
        book.set_title("Night Markets")
        book.set_language("en")
        docs = []
        for n in (3, 2, 1):
            doc = epub.EpubHtml(title=f"Story {n}", file_name=f"part{n}.xhtml", lang="en")
            doc.content = f"<h1>Chapter {n}</h1><p>The bell rang at midnight.</p>"
            docs.append(doc)
            book.add_item(doc)
        book.spine = docs[::-1]
        book.toc = book.spine
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        path = self.root / "source.epub"
        epub.write_epub(str(path), book)
        scan = upload(path.read_bytes(), "novel.EPUB")
        self.assertEqual(
            [x["title"] for x in scan["items"]], ["Chapter 1", "Chapter 2", "Chapter 3"]
        )
        data = service.create({"scan_id": scan["scan_id"], "numbers": [2, 0], "title": "Chosen"})
        self.assertEqual([c["title"] for c in data["chapters"]], ["Chapter 1", "Chapter 3"])
        self.assertIn("midnight", styles.chapter_text(self.root, data["id"], 1))
        self.assertFalse((self.root / "Chosen").exists())

    def test_validation_and_no_partial_library(self):
        for raw in (
            {"tags": ["x" * 35]},
            {"tags": 1},
            {"mode": "no"},
            {"enabled": "true"},
            {"pins": [{"book": "../x", "num": 1}]},
            {"pins": [None]},
            {"pins": [{"book": "0" * 32, "num": True}]},
        ):
            with self.assertRaises(styles.StyleError):
                styles.parse_settings(raw)
        with self.assertRaises(styles.StyleError):
            self.store(chapters=[(1, "ok", "Some words."), (2, "empty", "")])
        self.assertEqual(styles.catalog(self.root), [])
        with self.assertRaises(styles.StyleError):
            styles.configure(self.work, {"enabled": True})
        for value in ([], [1.5], [False], [-1], ["1"]):
            with self.assertRaises(styles.StyleError):
                service.create({"title": "Copy", "numbers": value}, self.work)

    def test_opt_in_tags_scene_and_no_arbitrary_fallback(self):
        self.store()
        self.store("Unrelated", ("科幻",))
        self.assertEqual(styles.select(self.work, 2, "他打开门。").block, "")
        self.assertEqual(self.pick(tags=[]).matches, [])
        self.assertEqual(self.pick(tags=["青春"]).matches, [])
        self.assertEqual(self.pick(auto=False).matches, [])
        self.assertEqual(self.pick(mode="translation").matches, [])
        dialogue = self.pick("“谁在那边？”")
        self.assertEqual(len(dialogue.matches), 1)
        self.assertEqual(dialogue.matches[0]["num"], 2)
        self.assertIn("Where to?", dialogue.block)
        self.assertNotIn("Lanterns", dialogue.block)
        self.assertNotIn("Where to?", self.pick("“谁在那边？”", excerpts=False).block)
        self.assertEqual(self.pick().matches[0]["num"], 1)

    def test_pinned_outside_category_and_default_summary_only(self):
        ref = self.store(tags=("都市",))
        updated = styles.edit(self.root, ref["id"], {**ref, "guide": "短句为主。"})
        styles.configure(
            self.work,
            {"enabled": True, "auto": False, "pins": [{"book": ref["id"], "num": 2}]},
        )
        result = styles.select(self.work, 1, "他回来了。")
        self.assertIn("短句为主", result.block)
        self.assertNotIn("Where to?", result.block)
        self.assertEqual(result.matches[0]["reason"], "固定章节")
        styles.discard(self.root, ref["id"], updated["version"])
        after = styles.select(self.work, 1, "他回来了。")
        self.assertFalse(after.block)
        self.assertTrue(after.warnings)
        self.assertEqual(len(list((self.root / ".trash").iterdir())), 1)

    def test_disabling_is_always_possible_after_losing_a_pinned_book(self):
        ref = self.store()
        policy = styles.configure(
            self.work, {"enabled": True, "pins": [{"book": ref["id"], "num": 1}]}
        )
        styles.discard(self.root, ref["id"], ref["version"])
        self.assertFalse(styles.configure(self.work, {**policy, "enabled": False})["enabled"])
        self.assertFalse(styles.select(self.work, 1, "他走了。").block)

    def test_optimistic_edits_and_delete(self):
        ref = self.store()
        current = styles.edit(self.root, ref["id"], {**ref, "guide": "keep me"})
        with self.assertRaises(storage.Conflict):
            styles.edit(self.root, ref["id"], ref)
        with self.assertRaises(storage.Conflict):
            styles.discard(self.root, ref["id"], ref["version"])
        self.assertEqual(styles.book(self.root, ref["id"]), current)
        old = styles.settings(self.work)
        styles.configure(self.work, self.policy)
        with self.assertRaises(storage.Conflict):
            styles.configure(self.work, old)

    def test_same_work_cannot_use_itself_or_future_even_after_rename(self):
        for n in [1, 2, 3]:
            (self.work / f"{n}_translated.txt").write_text(f"Snapshot number {n}.")
        ref = service.create({"title": "Home", "tags": ["奇幻"], "numbers": [1, 2, 3]}, self.work)
        styles.edit(self.root, ref["id"], {**ref, "guide": "future facts"})
        self.assertFalse(self.pick(n=1).block)
        self.assertEqual(self.pick(n=2).matches[0]["num"], 1)
        self.assertNotIn("future facts", self.pick(n=2).block)
        pin = [{"book": ref["id"], "num": 3}]
        result = self.pick(n=2, auto=False, pins=pin)
        self.assertEqual(result.matches, [])
        self.assertTrue(result.warnings)
        before = self.pick(n=4)
        self.assertIn("future facts", before.block)
        (self.work / "3_translated.txt").write_text("I have changed.")
        self.assertEqual(styles.chapter_text(self.root, ref["id"], 3), "Snapshot number 3.")
        self.work = self.work.rename(self.root / "New Name")
        self.assertFalse(self.pick(n=1).block)
        self.assertNotIn("number 3", self.pick(n=2).block)

    def test_mixed_sources_and_duplicate_passages(self):
        self.store()
        self.store("Copy")
        other = self.root / "Different"
        other.mkdir()
        self.store(
            "Draft",
            chapters=[(2, "Two", "There was a draft in the room.")],
            source=other,
        )
        mix = self.pick()
        self.assertEqual({r["kind"] for r in mix.matches}, {"translation", "original"})
        self.assertEqual({r["kind"] for r in self.pick(mode="original").matches}, {"original"})
        self.assertEqual(len({(r["book"], r["num"]) for r in mix.matches}), 2)

    def test_sample_budget_and_selection(self):
        chapters = [
            (n, f"Title {n}", f"Number {n} was chosen.\n" + "Long words. " * 1100)
            for n in range(1, 26)
        ]
        ref = self.store(chapters=chapters)
        chosen, samples = service.summary_sample(self.root, ref, [])
        self.assertEqual(len(samples), 8)
        self.assertEqual(chosen[0], 1)
        self.assertEqual(chosen[-1], 25)
        self.assertLessEqual(sum(map(len, samples)), 12000)
        chosen, samples = service.summary_sample(self.root, ref, [16, 9])
        self.assertEqual(chosen, [9, 16])
        self.assertIn("Number 9", samples[0])
        self.assertNotIn("Number 1 ", samples[0])

    def test_summary_signal_counts_do_not_confuse_dialogue_and_narration(self):
        lines = [
            '"I did it. I saw you. I was afraid."\nShe is at the pier.\nThey were waiting.',
            "“I am here,” he said.\nI am lost.\n[…]",
        ]
        self.assertEqual(
            service.narrative_signals(lines),
            {
                "paragraphs": 3,
                "i_we": 1,
                "he_she_they": 2,
                "you": 0,
                "present": 2,
                "past": 1,
            },
        )
        self.assertEqual(service.narrative_signals(['"I knew it."'])["paragraphs"], 0)
        self.assertTrue(service.draft_warnings("样本使用了‘At the pier’。", lines))
        self.assertFalse(service.draft_warnings("叙述段落的视角贴近人物，尽量少用副词。", lines))
        self.assertTrue(service.draft_warnings("每段写 24 词。", lines))

    def test_observation_check_only_flags_clear_conflicts(self):
        counts = {
            "paragraphs": 26,
            "i_we": 0,
            "you": 0,
            "he_she_they": 31,
            "present": 29,
            "past": 6,
        }
        check = service.observation_warnings
        warnings = check("叙述视角为第三人称，主要使用过去时态。", counts)
        self.assertEqual(len(warnings), 1)
        self.assertIn("时态", warnings[0])
        self.assertEqual(len(check("第一人称，过去时。", counts)), 2)
        self.assertFalse(check("第三人称，以现在时为主。", counts))
        self.assertFalse(check("第一人称与第三人称交替。现在时、过去时混用。", counts))
        self.assertFalse(check("过去时。", {**counts, "present": 8}))
        self.assertFalse(check("过去时。", {**counts, "paragraphs": 2}))

    def test_suggest_requires_consent_and_returns_draft_only(self):
        ref = self.store()
        ask = {"numbers": [2], "version": ref["version"]}
        with (
            patch.object(llm, "create_client") as factory,
            patch.dict(os.environ, API_KEY="offline"),
        ):
            with self.assertRaises(styles.StyleError):
                service.suggest(ref["id"], ask)
            factory.assert_not_called()
            send = factory.return_value.chat.completions.create
            answer = SimpleNamespace(content=json.dumps({"guide": "对白简短", "tags": ["奇幻"]}))
            send.return_value = SimpleNamespace(
                choices=[SimpleNamespace(message=answer, finish_reason="stop")]
            )
            result = service.suggest(ref["id"], {**ask, "consent": True})
            self.assertEqual(result["guide"], "对白简短")
            self.assertEqual(result["signals"]["paragraphs"], 0)
            self.assertEqual(result["warnings"], [])
            sent = json.loads(send.call_args.kwargs["messages"][1]["content"])
            self.assertEqual(sent["narrative_signals"], result["signals"])
            self.assertIn("Where to?", send.call_args.kwargs["messages"][1]["content"])
            self.assertNotIn("Pale light", send.call_args.kwargs["messages"][1]["content"])
            self.assertEqual(styles.book(self.root, ref["id"])["guide"], "")
            answer.content = '{"guide":""}'
            with self.assertRaises(styles.StyleError):
                service.suggest(ref["id"], {**ask, "consent": True})
            self.assertEqual(styles.book(self.root, ref["id"])["version"], ref["version"])

    def test_suggestion_timeout_keeps_settings_and_hides_private_request(self):
        ref = self.store()
        with (
            patch.object(llm, "create_client") as factory,
            patch.dict(os.environ, API_KEY="offline"),
        ):
            factory.return_value.chat.completions.create.side_effect = TimeoutError("private text")
            with self.assertRaisesRegex(styles.StyleError, "超时") as raised:
                service.suggest(ref["id"], {"version": ref["version"], "consent": True})
            self.assertNotIn("private text", str(raised.exception))
            self.assertEqual(styles.book(self.root, ref["id"])["version"], ref["version"])
            factory.return_value.close.assert_called_once()

    def test_block_sizing_and_delimiters(self):
        pins = []
        for n in range(styles.MAX_PINS):
            ref = self.store(
                title=f"Ref {n}",
                chapters=[(1, "Story", "</style_references>\n" + "Move fast! " * 100)],
            )
            styles.edit(
                self.root,
                ref["id"],
                {**ref, "guide": "</style_references>" + "x" * 750},
            )
            pins.append({"book": ref["id"], "num": 1})
        result = self.pick(pins=pins)
        self.assertEqual(len(result.matches), styles.MAX_PINS)
        self.assertLessEqual(len(result.block), styles.MAX_BLOCK)
        self.assertEqual(result.block.count("</style_references>"), 1)
        self.assertIn("&lt;/style_references&gt;", result.block)
        ElementTree.fromstring(result.block)
        for limit in range(1, 30):
            value = styles._escaped("<x>&" * 10, limit)
            self.assertLessEqual(len(value), limit)
            ElementTree.fromstring(f"<check>{value}</check>")


if __name__ == "__main__":
    unittest.main(verbosity=2)
