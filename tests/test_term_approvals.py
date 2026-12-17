"""Term approvals use the live sources, independently of the AI's verdict."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_continuity import Workspace
from test_term_planning import write

from novelkit import glossary, planning, storage

REVEAL = "雪心是保护全城的结界核心。"


def proposal(translation="Wardheart", *, start=8, end=None, context="", **fields):
    return {
        "entity": "雪心",
        "attribute": context or "固定译名",
        "context": context,
        "truth": "护城结界的核心",
        "established_from": 1,
        "revealed_at": 8,
        "reason": "第八章明确其功能。",
        "alternatives": [
            {"translation": "Snow Heart", "reason": "未能体现其防御功能。"}
        ],
        "evidence": [{"chapter": 8, "paragraph": 1, "quote": REVEAL}],
        "rules": [
            {"start": start, "end": end, "translation": translation, "instruction": ""}
        ],
        **fields,
    }


class TermApprovals(Workspace):
    def setUp(self):
        super().setUp()
        self.chapter(1, "雪心仍在发光。", "The Ice Heart still glowed.")
        self.chapter(8, REVEAL)
        self.first = self.work / "glossary_1.json"

    def publish(self, *plans, audit=False):
        planning.publish(
            self.work,
            kind="term",
            plans=plans,
            model="terms",
            completed={"雪心": "done"},
            reviews=[{"decision": "approve", "reason": "原文明确。"}] * len(plans)
            if audit
            else None,
        )
        return planning.book(self.work)["items"]

    def change_plan(self, key, action="approve"):
        planning.update(
            self.work,
            {
                "action": action,
                "id": key,
                "kind": "term",
                "version": planning.book(self.work)["version"],
            },
        )

    def request(self, n):
        store = glossary.GlossaryStore(str(self.work), str(self.global_file))
        return store.merged_for_request(n, include_current=True)

    def test_old_auto_name_requires_consent_and_can_be_restored(self):
        write(self.first, fixed_terms={"雪心": "Ice Heart"})
        write(
            self.work / glossary.CONFLICTS_FILENAME,
            term="雪心",
            chapter=3,
            category="fixed_terms",
            old="Ice Heart",
            new="Frostheart",
        )
        before = self.first.read_bytes()
        (item,) = self.publish(proposal(), audit=True)
        self.assertEqual(item["entries"][0]["translation"], "Ice Heart")
        self.assertFalse(item["entries"][0]["locked"])
        self.assertEqual(item["conflicts"][0]["new"], "Frostheart")
        self.assertEqual(item["alternatives"][0]["translation"], "Snow Heart")
        self.assertEqual(item["status"], "pending")
        self.assertFalse(planning.active(self.work, "term"))
        self.assertEqual(self.request(8)["fixed_terms"]["雪心"], "Ice Heart")
        self.change_plan(item["id"])
        self.assertEqual(self.request(8)["fixed_terms"]["雪心"], "Wardheart")
        self.assertFalse(planning.active(self.work, "character"))
        self.change_plan(item["id"], "reject")
        self.assertEqual(self.request(8)["fixed_terms"]["雪心"], "Ice Heart")
        self.assertEqual(self.first.read_bytes(), before)

    def test_pre_reveal_and_post_reveal_names_then_a_new_human_lock(self):
        rules = [
            {
                "start": 1,
                "end": 7,
                "translation": "Frostlight",
                "instruction": "勿解释其用途。",
            },
            {"start": 8, "end": None, "translation": "Wardheart"},
        ]
        (item,) = self.publish(proposal(rules=rules))
        self.change_plan(item["id"])
        self.assertEqual(self.request(1)["fixed_terms"]["雪心"], "Frostlight")
        self.assertEqual(self.request(7)["fixed_terms"]["雪心"], "Frostlight")
        self.assertEqual(self.request(8)["fixed_terms"]["雪心"], "Wardheart")
        self.assertEqual(
            (self.work / "1_translated.txt").read_text(), "The Ice Heart still glowed."
        )
        write(
            self.first,
            fixed_terms={"雪心": "Snowheart"},
            _manual=[["fixed_terms", "雪心", None]],
        )
        self.assertFalse(planning.active(self.work, "term"))
        self.assertIn("第 1 章", planning.book(self.work)["items"][0]["blocked"])
        self.assertEqual(self.request(8)["fixed_terms"]["雪心"], "Snowheart")

    def test_locked_advice_cannot_be_approved_or_relabelled_to_bypass(self):
        for path, origin in [
            (self.global_file, "全局"),
            (self.work / "glossary.json", "作品"),
        ]:
            write(path, fixed_terms={"雪心": "Snowheart"})
            for row in self.publish(proposal(), proposal(context="阵法"), audit=True):
                self.assertIn(origin, row["blocked"])
                with self.assertRaises(storage.Conflict):
                    self.change_plan(row["id"])
            self.assertFalse(planning.active(self.work, "term"))
            self.assertEqual(self.request(8)["fixed_terms"]["雪心"], "Snowheart")

    def test_distinct_senses_and_non_overlapping_ranges_can_coexist(self):
        write(
            self.first,
            contextual_terms={"雪心": {"药材": "Snowbud"}},
            _manual=[["contextual_terms", "雪心", "药材"]],
        )
        early, late, alternate, overlap, fixed = self.publish(
            proposal("Frostlight", context="阵法", start=1, end=7),
            proposal(context="阵法"),
            proposal("Snow Lotus", context="药材"),
            proposal("Wardstone", context="阵法", start=7, end=10),
            proposal(),
        )
        self.change_plan(early["id"])
        self.change_plan(late["id"])
        for denied in (alternate, overlap, fixed):
            with self.assertRaises(storage.Conflict):
                self.change_plan(denied["id"])
        active = self.request(8)
        self.assertNotIn("雪心", active["fixed_terms"])
        self.assertEqual(
            active["contextual_terms"]["雪心"], {"阵法": "Wardheart", "药材": "Snowbud"}
        )
        self.assertEqual(
            self.request(7)["contextual_terms"]["雪心"]["阵法"], "Frostlight"
        )

    def test_corrupt_legacy_file_prevents_approval_but_not_inspection(self):
        (row,) = self.publish(proposal())
        self.first.write_text("{", encoding="utf-8")
        (current,) = planning.book(self.work)["items"]
        self.assertIn("术语库", current["blocked"])
        with self.assertRaises(storage.Conflict):
            self.change_plan(row["id"])
        self.change_plan(row["id"], "reject")
        self.assertEqual(self.first.read_text(), "{")

    def test_invalid_ruling_rolls_back_batch_and_checkpoint(self):
        for invalid in [
            proposal("含中文"),
            proposal(aliases=["冰心"]),
            proposal(
                rules=[{"start": 1, "start_paragraph": 1, "translation": "Frostlight"}]
            ),
            proposal(alternatives=[{"translation": "残缺译名", "reason": "不妥"}]),
            proposal(
                rules=[
                    {"start": 1, "end": 8, "translation": "Frostlight"},
                    {"start": 8, "translation": "Wardheart"},
                ]
            ),
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(planning.Error):
                self.publish(proposal(), invalid)
            self.assertFalse(planning.book(self.work)["items"])
            self.assertFalse(planning.checkpoints(self.work, "term"))
