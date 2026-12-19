"""Blank translations remain editable files, but never count as finished chapters."""

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_novelkit import FakeClient, FakeResponse

from novelkit import storage, text
from scripts import translate
from webpanel import server

editor = server.editor_service
library = server.library


class BlankTranslations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "月光"
        self.work.mkdir()
        env = patch.dict(os.environ, NOVELKIT_WORKSPACE=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        for number in (1, 2, 4):
            (self.work / f"{number}_origin.txt").write_text(
                "月色如水。", encoding="utf-8"
            )
        self.empty = self.work / "1_translated.txt"
        self.empty.touch()
        self.blank = self.work / "2_translated.txt"
        self.blank.write_text("\n\t\u3000\u00a0 ", encoding="utf-8")
        self.done = self.work / "4_translated.txt"
        self.done.write_text(" " * 2048 + "Moonlight.", encoding="utf-8")
        self.match = re.fullmatch(r"(?P<work>.+)", self.work.name)

    def engine(self, *options):
        args = translate.build_parser().parse_args(
            ["--dir", str(self.work), "--retries", "0", *options]
        )
        return translate.Translator(args)

    def test_status_and_editable_files_are_distinct(self):
        orphan = self.work / "9_translated.txt"
        orphan.touch()
        [summary] = library.list_works()
        self.assertEqual(summary["chapters"], 3)
        self.assertEqual(summary["translated"], 1)
        self.assertEqual(summary["pending"], 2)
        self.assertEqual(summary["next_pending"], 1)
        self.assertEqual(summary["first_translated"], 4)
        chapters = library.chapter_inventory(self.work)
        self.assertEqual([row["num"] for row in chapters], [1, 2, 4, 9])
        for row in chapters:
            chapter = library.read_chapter(self.work, row["num"])
            self.assertEqual(row["has_translated"], row["num"] == 4)
            self.assertEqual(chapter["has_translated"], row["has_translated"])
            self.assertEqual(bool(chapter["en_paragraphs"]), row["has_translated"])
        inventory = editor.inventory(self.work)
        self.assertEqual(inventory["missing_translated"], [1, 2])
        self.assertEqual(inventory["empty_translated"], [1, 2, 9])
        self.assertEqual(inventory["missing_origin"], [9])
        self.assertEqual(inventory["numbers"], [1, 2, 4, 9])
        self.assertEqual(editor.read_text(self.work, 1, "translated"), "")
        with self.assertRaises(editor.EditorConflict):
            editor.save_text(self.work, 1, "translated", "New.", create=True)
        self.assertFalse(
            editor.save_text(self.work, 1, "translated", "New.")["created"]
        )
        self.assertEqual(library.work_summary(self.work)["next_pending"], 2)

    def test_inventory_cache_invalidates_and_does_not_authorize_writes(self):
        with patch.object(text, "_has_body", wraps=text._has_body) as read:
            library.work_summary(self.work)
            self.assertEqual(read.call_count, 2)
            editor.inventory(self.work)
            library.work_summary(self.work)
            self.assertEqual(read.call_count, 2)
            self.assertFalse(text.has_translation(self.blank))
            self.assertEqual(read.call_count, 3)
            previous = self.blank.stat()
            storage.replace(self.blank, "x" * previous.st_size)
            os.utime(self.blank, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            self.assertEqual(library.work_summary(self.work)["translated"], 2)
            self.assertEqual(read.call_count, 4)

    def test_panel_batch_accepts_blanks_but_preserves_overwrite_and_version_checks(
        self,
    ):
        with (
            patch.object(server, "_json_response") as response,
            patch.object(
                server.jobs_service, "start_translate", return_value={"ok": True}
            ) as queue,
        ):
            server.api_translate(None, self.match, {"chapter": "1,2"}, {})
            versions = queue.call_args.kwargs["expected_versions"]
            self.assertEqual(
                versions, {n: storage.version(self.work, n) for n in (1, 2)}
            )
            self.assertFalse(queue.call_args.kwargs["force"])
            server.api_translate(None, self.match, {"chapter": "1,4"}, {})
            self.assertEqual(response.call_args.args[2], 409)
            self.empty.unlink()
            with self.assertRaises(storage.Conflict):
                server.api_translate(
                    None, self.match, {"chapter": 1, "version": versions[1]}, {}
                )
            editor.save_text(self.work, 2, "translated", "Edited.")
            engine = self.engine()
            engine.queued_versions = versions
            with self.assertRaises(storage.Conflict):
                engine.translate_chapter(2)
            self.assertEqual(self.blank.read_text(), "Edited.")
            queue.assert_called_once()

    def test_partial_actions_require_a_draft(self):
        with patch.object(server.jobs_service, "start") as queue:
            for action in (server.api_refine, server.api_retranslate):
                for number in (1, 2):
                    with self.assertRaisesRegex(server.RequestError, "暂无译文"):
                        action(None, self.match, {"chapter": number, "rows": [1]}, {})
            queue.assert_not_called()

    def test_cli_queue_and_first_translation_treat_blanks_as_pending(self):
        engine = self.engine("--tasks", "10")
        self.assertEqual(engine.select_targets(), [1, 2])
        self.assertEqual(self.engine("--tasks", "1").select_targets(), [1])
        self.assertEqual(
            self.engine("--tasks", "10", "--force").select_targets(), [1, 2, 4]
        )
        previous = self.blank.read_bytes()
        engine.client = FakeClient(
            [FakeResponse("The moonlight poured through the window like water. " * 4)]
        )
        outcome = engine.translate_chapter(2)
        self.assertTrue(outcome.salvaged)
        self.assertEqual(outcome.status, "ok")
        self.assertEqual(engine.select_targets(), [1])
        [backup] = (self.work / ".backups").glob("2_translated.txt.bak-*")
        self.assertEqual(backup.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
