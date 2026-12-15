"""Manual edits are evidence for review, never automatic translation rules."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from novelkit import memory, preferences, storage, story
from webpanel.services import editor


class EditLearning(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.path = self.work / preferences.FILE

    def update(self, action="settings", **kw):
        version = story.book(self.work)["version"]
        return story.update(self.work, {"action": action, "version": version, **kw})

    def items(self):
        return story.book(self.work)["items"]

    def chapter(self, n, en):
        (self.work / f"{n}_origin.txt").write_text("九爷冷笑。", encoding="utf-8")
        (self.work / f"{n}_translated.txt").write_text(en, encoding="utf-8")

    def edit(self, n, en):
        return editor.save_text(self.work, n, "translated", en, manual=True)

    def test_manual_only_disabled_and_conflict_do_not_record(self):
        self.chapter(1, "He sneered coldly.")
        with self.assertRaises(storage.Conflict):
            editor.save_translation_row(self.work, 1, 1, "He sneered.", "old")
        editor.save_text(
            self.work, 1, "translated", "He sneered."
        )  # candidate acceptance
        editor.save_text(self.work, 1, "origin", "他笑了。", manual=True)
        self.assertFalse((self.work / story.FILE).exists())
        self.edit(1, "He sneered coldly.")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.items(), [])

    def test_row_and_earlier_chapter_edits_have_locatable_evidence(self):
        self.update(learning=True)
        self.chapter(9, "He sneered coldly.")
        editor.save_translation_row(
            self.work, 9, 1, "He sneered.", storage.version(self.work, 9)
        )
        self.assertEqual(self.items(), [])
        self.chapter(2, "He turned.\n\nShe sneered coldly.")
        self.edit(2, "He turned.\n\nShe sneered.")
        (draft,) = self.items()
        self.assertEqual(draft["kind"], "preference")
        self.assertEqual(draft["status"], "pending")
        self.assertEqual(draft["revealed"], 10)
        self.assertFalse(draft["stale"])
        self.assertEqual(
            (draft["before"], draft["after"]), ("sneered coldly", "sneered")
        )
        self.assertEqual(
            (draft["chapter"], draft["paragraph"], draft["quote"]),
            (9, 1, "He sneered."),
        )
        self.assertEqual(
            [(s["chapter"], s["paragraph"]) for s in draft["samples"]], [(2, 2), (9, 1)]
        )
        self.assertEqual(
            draft["samples"][0]["digest"], hashlib.sha256(b"She sneered.").hexdigest()
        )
        self.update("reject", ids=[draft["id"]])
        self.chapter(10, "They sneered coldly.")
        self.edit(10, "They sneered.")
        self.update(learning=False)
        self.assertTrue(self.path.exists())
        self.update("clear_history")
        self.assertFalse(self.path.exists())
        self.assertEqual([r["status"] for r in self.items()], ["rejected"])

    def test_repetition_in_one_paragraph_or_stale_evidence_does_not_count(self):
        self.update(learning=True)
        self.chapter(1, "This young master said so.")
        for _ in range(2):
            self.edit(1, "I said so.")
            self.edit(1, "This young master said so.")
        self.edit(1, "I said so.")
        self.chapter(1, "She said so.")  # external change
        self.chapter(2, "This young master said nothing.")
        self.edit(2, "I said nothing.")
        self.assertEqual(self.items(), [])
        self.chapter(3, "This young master will stay.")
        self.edit(3, "I will stay.")
        (draft,) = self.items()
        self.assertEqual([s["chapter"] for s in draft["samples"]], [2, 3])

    def test_ambiguous_edits_skipped_and_no_history_corruption(self):
        self.update(learning=True)
        self.chapter(2, "He smiled.\nDo not leave.\nHer body trembled.")
        self.edit(2, "She smiled.\nDo leave.\nHer body trembled!")
        self.edit(2, "A completely different chapter.")
        self.assertFalse(self.path.exists())
        self.path.write_text("damaged", encoding="utf-8")
        with self.assertLogs("novelkit.preferences", level="WARNING"):
            self.assertTrue(self.edit(2, "A different chapter.")["ok"])
        self.assertEqual(self.path.read_text(), "damaged")
        self.assertEqual(self.items(), [])

    def test_reviewed_preferences_stale_and_new_samples_require_a_new_review(self):
        self.update(learning=True)
        for n in [1, 3]:
            self.chapter(n, "He sneered coldly.")
            self.edit(n, "He sneered.")
        (draft,) = self.items()
        self.assertFalse(memory.select(self.work, 4, "他笑了。").block)
        self.update("approve", ids=[draft["id"]])
        self.assertFalse(memory.select(self.work, 3, "他笑了。").block)
        block = memory.select(self.work, 4, "他笑了。").block
        self.assertIn("sneered coldly", block)
        self.assertNotIn("He sneered.", block)
        self.chapter(1, "He laughed.")
        self.assertFalse(memory.select(self.work, 4, "他笑了。").block)
        self.chapter(5, "She sneered coldly.")
        self.edit(5, "She sneered.")
        (new,) = [i for i in self.items() if not i["stale"]]
        self.assertEqual(new["status"], "pending")
        self.assertEqual(new["revealed"], 6)
        self.assertFalse(memory.select(self.work, 6, "她笑了。").block)

    def test_only_manual_edits_and_correct_phrase_occurrence(self):
        self.update(learning=True)
        self.chapter(1, "She whispered coldly.")
        editor.save_text(self.work, 1, "translated", "She whispered.")
        editor.save_text(self.work, 1, "origin", "她说。", manual=True)
        self.assertFalse(self.path.exists())
        prefix = "She whispered. " + "I walked. " * 40
        self.chapter(2, "She whispered coldly.")
        self.edit(2, "She whispered.")
        self.chapter(3, prefix + "I looked out. He whispered coldly.")
        self.edit(3, prefix + "I looked out. He whispered.")
        (draft,) = self.items()
        self.assertIn("He whispered.", draft["quote"])
        self.assertLessEqual(len(draft["quote"]), 240)

    def test_bounded_history_and_single_chapter_sample_group(self):
        self.update(learning=True)
        self.chapter(1, "Fellow Daoist, hurry!\nFellow Daoist, wait!\nGo slowly.")
        with patch.object(preferences, "LIMIT", 2):
            self.edit(1, "Daoist, hurry!\nDaoist, wait!\nGo slowly.")
            self.edit(1, "Daoist, hurry!\nDaoist, wait!\nGo quickly.")
        self.assertEqual(len(json.loads(self.path.read_bytes())), 2)
        (draft,) = self.items()
        self.assertEqual(draft["before"], "Fellow Daoist")


if __name__ == "__main__":
    unittest.main()
