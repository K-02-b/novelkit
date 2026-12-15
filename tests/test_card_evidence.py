"""Source-bound continuity cards. Exercises actual memory writes and prompt selection."""

import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_continuity import ORIGIN, SOURCE, Workspace, response
from test_novelkit import FakeClient

from novelkit import config, memory, storage
from webpanel.services import continuity


class CardEvidence(Workspace):
    def test_drafts_pin_the_real_paragraph_and_ignore_model_metadata(self):
        self.chapter(2, "前言。\n\n九爷是船主的女儿。她站在岸边。")
        client = FakeClient(
            [
                response(
                    cards=[
                        {
                            "name": "九爷",
                            "facts": "船主之女",
                            "evidence": "九爷是船主的女儿。",
                            "source": {"chapter": 200, "digest": "fake"},
                        }
                    ]
                )
            ]
        )
        client.close = lambda: None
        with (
            patch.object(continuity.llm, "create_client", return_value=client),
            patch.object(config, "get_api_key", return_value="test"),
        ):
            drafts = continuity.suggest(
                self.work,
                2,
                {
                    "rows": [2],
                    "consent": True,
                    "chapter_version": storage.version(self.work, 2),
                },
            )["drafts"]
        card = drafts[0]["card"]
        self.assertEqual(
            card["source"],
            {
                "chapter": 2,
                "paragraph": 2,
                "quote": "九爷是船主的女儿。",
                "digest": hashlib.sha256(
                    "九爷是船主的女儿。她站在岸边。".encode()
                ).hexdigest(),
            },
        )
        self.assertEqual(memory.load(self.work)["cards"], [])
        self.chapter(2, "前言。\n九爷是船主的女儿。那是谎话。")
        with self.assertRaises(storage.Conflict):
            self.change("save", card=card)
        self.assertEqual(memory.load(self.work)["cards"], [])

    def test_stale_latest_does_not_resurrect_previous_or_associate_aliases(self):
        self.card()
        self.chapter(8, "天亮了。\n阿九当上了船长。此事无疑。")
        self.chapter(9, "阿九回来了。")
        self.card(
            chapter=8,
            facts="船长",
            source=memory.bind_source(self.work, 8, "阿九当上了船长。"),
        )
        self.assertIn("船长", memory.select(self.work, 9, "阿九").block)
        self.assertNotIn("此事无疑", memory.select(self.work, 9, "阿九").block)
        self.chapter(8, "天亮了。\n阿九当上了船长。那是梦。")
        self.assertEqual(memory.select(self.work, 9, "九爷").block, "")
        self.assertEqual(memory.select(self.work, 9, "阿九").block, "")
        self.assertIn("she/her", memory.select(self.work, 7, "阿九").block)
        self.assertEqual(memory.current(memory.load(self.work), 9, self.work), [])
        self.assertEqual(
            [i["stale"] for i in continuity.book(self.work, 9)["cards"]], [False, True]
        )
        result = continuity.preview(
            self.work,
            9,
            {"chapter_version": storage.version(self.work, 9), "keyword": "阿九"},
        )
        self.assertFalse(result["cards"])
        self.assertFalse(any(item["aliases"] for item in result["matches"]))

    def test_only_unmodified_unmoved_unique_evidence_is_reusable(self):
        quote = "九爷是船主的女儿。\n“别慌，我来。”"
        self.card(source=memory.bind_source(self.work, 1, quote))
        for changed in (ORIGIN + "\n无关句子。", ORIGIN + "\n\n"):
            self.chapter(1, changed, "A new translation.")
            self.assertTrue(memory.select(self.work, 2, "阿九").cards)
        for changed in (
            "新段。\n" + ORIGIN,
            ORIGIN.replace("缆绳", "船桨"),
            ORIGIN + "\n" + ORIGIN,
        ):
            self.chapter(1, changed)
            self.assertFalse(memory.select(self.work, 2, "阿九").cards)
        (self.work / "1_origin.txt").unlink()
        self.assertFalse(memory.select(self.work, 2, "阿九").cards)

    def test_explicit_rebind_checks_source_revision_and_old_clients_keep_anchor(self):
        first = self.card(source=memory.bind_source(self.work, 1, "九爷"))["cards"][0]
        pending = {"chapter": 1, "name": "九爷", "facts": "船主的妹妹"}
        old = storage.version(self.work, 1)
        self.chapter(1, ORIGIN.replace("女儿", "妹妹"))
        with self.assertRaises(storage.Conflict):
            self.change("save", card=pending, id=first["id"])
        pending["source"] = {"chapter": 1, "quote": "九爷是船主的妹妹。"}
        with self.assertRaises(storage.Conflict):
            self.change(
                "save", card=pending, id=first["id"], rebind=True, chapter_version=old
            )
        self.change(
            "save",
            card=pending,
            id=first["id"],
            rebind=True,
            chapter_version=storage.version(self.work, 1),
        )
        self.assertIn("妹妹", memory.select(self.work, 2, "九爷").block)
        self.change("save", card={**pending, "source": None}, id=first["id"])
        self.chapter(1, ORIGIN)
        self.assertIn("妹妹", memory.select(self.work, 2, "九爷").block)

    def test_reject_future_ambiguous_or_unrelated_evidence(self):
        self.chapter(10, "九爷九爷九爷。")
        with self.assertRaisesRegex(memory.MemoryInputError, "多次"):
            memory.bind_source(self.work, 10, "九爷九爷")
        with self.assertRaisesRegex(memory.MemoryInputError, "早于"):
            self.card(source=memory.bind_source(self.work, 10, "九爷。"))
        with self.assertRaisesRegex(memory.MemoryInputError, "名称"):
            self.card(source=memory.bind_source(self.work, 1, "别慌"))
        with self.assertRaises(memory.MemoryInputError):
            memory.bind_source(self.work, "../", "九爷")

    def test_source_edit_during_generation_prevents_writeback(self):
        self.card(source=memory.bind_source(self.work, 1, "九爷"))
        self.chapter(300, SOURCE)
        engine = self.engine([])

        def incoming(*args, **kwargs):
            self.chapter(1, ORIGIN.replace("女儿", "儿子"))
            return response(
                translated_content='"Steady now." Boss Nine draped her coat over the child.'
            )

        engine._create = incoming
        with self.assertRaisesRegex(storage.Conflict, "记忆"):
            engine.translate_chapter(300)
        self.assertFalse((self.work / "300_translated.txt").exists())


if __name__ == "__main__":
    unittest.main()
