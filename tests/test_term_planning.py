"""Term discovery, authority and chapter-specific use without model or network."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import config, glossary, memory, planning, storage
from novelkit import term_planning as terms


def write(path, **payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def plan(entity, translation, *, context="", start=1, end=None):
    return {
        "entity": entity,
        "context": context,
        "rules": [{"start": start, "end": end, "translation": translation}],
    }


class TermPlanningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.work = root / "书"
        self.work.mkdir()
        self.book = self.work / "glossary.json"
        self.shared = root / "glossary.json"
        self.first = self.work / "glossary_1.json"
        override = patch.object(config, "GLOBAL_GLOSSARY_PATH", self.shared)
        override.start()
        self.addCleanup(override.stop)

    def test_catalog_discovers_late_definitions_and_conflicting_names(self):
        write(self.shared, fixed_terms={"无关": "Unrelated", "阵眼": "Core"})
        write(self.first, fixed_terms={"阵眼": "Focus"})
        path = self.work / glossary.CONFLICTS_FILENAME
        with path.open("wb") as stream:
            stream.write(b"not json\n\xff\n[]\n")
            for n in range(1, 7):
                stream.write(
                    json.dumps(
                        {
                            "term": "龙筋",
                            "category": "fixed_terms",
                            "chapter": n,
                            "old": "Dragon Tendon",
                            "new": "Dragon Sinew",
                        }
                    ).encode()
                    + b"\n"
                )
        entries = terms.catalog(
            self.work,
            {1: "阵眼、龙筋、【大还丹】和《玄机录》。", 20: "灵脉是指地下的能量通道。"},
        )
        self.assertEqual(set(entries), {"阵眼", "龙筋", "大还丹", "玄机录", "灵脉"})
        self.assertNotIn("龙筋", terms.catalog(self.work))
        self.assertEqual(
            terms.catalog(self.work, include_conflicts=True)["龙筋"], entries["龙筋"]
        )
        self.assertEqual(
            [x["chapter"] for x in entries["龙筋"]["conflicts"]], [3, 4, 5, 6]
        )
        self.assertEqual(
            [(x["source"], x["locked"]) for x in entries["阵眼"]["entries"]],
            [("global", True), ("chapter", False)],
        )

    def test_human_terms_and_each_context_are_protected(self):
        write(self.book, fixed_terms={"丹田": "Dantian"})
        write(self.shared, fixed_terms={"阵眼": "Core"})
        write(
            self.first,
            fixed_terms={"天门": "Heaven's Gate", "九鼎": "Old"},
            contextual_terms={"灵脉": {"身体": "Meridian", "地理": "Spirit Vein"}},
            _manual=[
                ["fixed_terms", "天门", None],
                ["contextual_terms", "灵脉", "身体"],
            ],
        )
        catalog = terms.catalog(self.work)
        for word, source in [("丹田", "作品"), ("阵眼", "全局"), ("天门", "第 1 章")]:
            self.assertIn(source, terms.blocked(catalog[word], plan(word, "New")))
        self.assertFalse(terms.blocked(catalog["九鼎"], plan("九鼎", "Nine Tripods")))
        self.assertFalse(terms.blocked(catalog["天门"], plan("天门", "Heaven's Gate")))
        self.assertTrue(
            terms.blocked(catalog["天门"], plan("天门", "Gate", context="身体"))
        )
        self.assertTrue(terms.blocked(catalog["灵脉"], plan("灵脉", "Ley Line")))
        self.assertIn(
            "身体", terms.blocked(catalog["灵脉"], plan("灵脉", "Vein", context="身体"))
        )
        self.assertFalse(
            terms.blocked(catalog["灵脉"], plan("灵脉", "Ley Line", context="地理"))
        )
        self.assertFalse(
            terms.blocked(catalog["灵脉"], plan("灵脉", "Lineage", context="血脉"))
        )
        self.assertEqual(set(catalog), {"丹田", "阵眼", "天门", "灵脉", "九鼎"})

    def test_changed_manual_metadata_is_not_treated_as_automatic(self):
        write(self.first, fixed_terms={"灵脉": "Vein"})
        candidate = plan("灵脉", "Meridian")
        self.assertFalse(terms.blocked(terms.catalog(self.work)["灵脉"], candidate))
        write(
            self.first,
            fixed_terms={"灵脉": "Vein"},
            _manual=[["fixed_terms", "灵脉", None]],
        )
        self.assertTrue(terms.blocked(terms.catalog(self.work)["灵脉"], candidate))
        write(self.first, fixed_terms={"灵脉": "Vein"}, _manual="损坏")
        with self.assertRaises(storage.Conflict):
            terms.catalog(self.work)
        self.first.unlink()
        self.first.symlink_to(self.shared)
        with self.assertRaises(storage.Conflict):
            terms.catalog(self.work)

    def test_stamp_and_cached_entries_track_replacements_without_mutation(self):
        initial = terms.stamp(self.work)
        write(self.shared, fixed_terms={"天门": "Gate"})
        before = terms.stamp(self.work)
        self.assertNotEqual(initial, before)
        terms.catalog(self.work)["天门"]["entries"][0]["translation"] = "Injected"
        self.assertEqual(
            terms.catalog(self.work)["天门"]["entries"][0]["translation"], "Gate"
        )
        update = self.work / "updated.json"
        write(update, fixed_terms={"天门": "Door"})
        update.replace(self.shared)
        self.assertEqual(
            terms.catalog(self.work)["天门"]["entries"][0]["translation"], "Door"
        )
        after = terms.stamp(self.work)
        self.assertNotEqual(before, after)
        (self.work / glossary.CONFLICTS_FILENAME).touch()
        self.assertNotEqual(after, terms.stamp(self.work))

    def test_active_window_and_newly_named_senses_leave_legacy_data_unchanged(self):
        write(
            self.first,
            fixed_terms={"灵脉": "Vein", "圣石": "Stone"},
            contextual_terms={"神门": {"人体": "Shenmen"}},
        )
        write(self.work / "glossary_2.json", fixed_terms={"天桥": "Bridge"})
        before = self.first.read_bytes()
        store = glossary.GlossaryStore(str(self.work))
        stages = plan("圣石", "Relic", start=2, end=3)
        stages["rules"].append({"start": 4, "end": None, "translation": "Heartstone"})
        sense = plan("灵脉", "Ley Line", context="地理", start=2, end=3)
        gate = plan("神门", "Divine Gate", context="地理", start=2, end=3)
        with patch.object(
            planning, "active", return_value=[stages, sense, gate]
        ) as active:
            early = store.merged_for_request(2)
            active.assert_called_once_with(self.work, kind="term")
            self.assertEqual(store.request_plans, [stages, sense, gate])
            self.assertEqual(early["fixed_terms"], {"圣石": "Relic"})
            self.assertEqual(
                early["contextual_terms"],
                {
                    "灵脉": {"地理": "Ley Line"},
                    "神门": {"人体": "Shenmen", "地理": "Divine Gate"},
                },
            )
            self.assertEqual(
                store.merged_for_request(2, include_current=True)["fixed_terms"],
                {"圣石": "Relic", "天桥": "Bridge"},
            )
            self.assertEqual(
                store.merged_for_request(3)["fixed_terms"]["圣石"], "Relic"
            )
            late = store.merged_for_request(4)
            self.assertEqual(late["fixed_terms"]["圣石"], "Heartstone")
            self.assertEqual(late["fixed_terms"]["灵脉"], "Vein")
            self.assertEqual(late["contextual_terms"], {"神门": {"人体": "Shenmen"}})
            active.return_value = []
            self.assertEqual(
                store.merged_for_request(4)["fixed_terms"]["圣石"], "Stone"
            )
        self.assertEqual(self.first.read_bytes(), before)
        store.reset()
        self.assertIsNone(store.request_plans)

    def test_transient_names_never_become_auto_terms(self):
        store = glossary.GlossaryStore(str(self.work))
        records = [plan("灵脉", "Ley Line", context="地理"), plan("圣石", "Relic")]
        with patch.object(planning, "active", return_value=records):
            store.merged_for_request(1)
            clean, conflicts = store.sanitize_chapter(
                1,
                {
                    "fixed_terms": {
                        "灵脉": "Ley Line",
                        "圣石": "Relic",
                        "天门": "Gate",
                    },
                    "contextual_terms": {"灵脉": {"人体": "Meridian", "地理": "Vein"}},
                },
                allow_changes=True,
            )
        self.assertEqual(clean["fixed_terms"], {"天门": "Gate"})
        self.assertEqual(clean["contextual_terms"], {"灵脉": {"人体": "Meridian"}})
        self.assertEqual([x["old"] for x in conflicts], ["按语境选词", "Ley Line"])
        self.assertTrue(
            all(
                x["action"] == "ignored" and x["reason"] == "translation_plan"
                for x in conflicts
            )
        )
        store.merged_for_translation(1)
        clean, _ = store.sanitize_chapter(1, {"fixed_terms": {"圣石": "Stone"}})
        self.assertEqual(clean["fixed_terms"], {"圣石": "Stone"})

    def test_names_and_translations_are_single_line(self):
        self.assertEqual(terms.term("  圣石  "), "圣石")
        self.assertEqual(
            terms.english(" Heart of the King’s Vale "), "Heart of the King’s Vale"
        )
        for invalid in (None, "Heart\nStone", "圣石", "Stone圣", "a" * 161):
            with self.assertRaises(memory.MemoryInputError):
                terms.english(invalid)
        for invalid in (None, "Stone", "圣\x00石", "石" * 65):
            with self.assertRaises(memory.MemoryInputError):
                terms.term(invalid)


if __name__ == "__main__":
    unittest.main()
