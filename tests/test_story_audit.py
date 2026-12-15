"""Offline checks for overlapping timelines and redundant story drafts."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit.story_audit import audit


def fact(key, chapter=1, **fields):
    return {
        "id": key,
        "kind": "identity",
        "subject": "九爷",
        "object": "",
        "value": "船主的女儿",
        "chapter": chapter,
        "paragraph": 1,
        "quote": "九爷是船主的女儿。",
        "revealed": chapter,
        "until": None,
        "known_by": [],
        "status": "approved",
        "stale": False,
        **fields,
    }


def alias(key, chapter=1, **fields):
    return fact(key, chapter, kind="alias", object="小九", **fields)


def edit(key, replacement, **fields):
    return fact(
        key, kind="preference", before="Young Master", after=replacement, **fields
    )


class StoryAudit(unittest.TestCase):
    def test_stale_and_rejected_are_never_witnesses(self):
        items = [
            fact("a", stale=True),
            fact("b", status="rejected", stale=True),
            fact("c", status="rejected", value="船长"),
            fact("d"),
            edit("e", "I", stale=True, subject=""),
        ]
        original = copy.deepcopy(items)
        report = audit(items, [])
        self.assertEqual(items, original)
        self.assertEqual([r["kind"] for r in report], ["stale", "stale"])
        self.assertEqual([r["ids"] for r in report], [["a"], ["e"]])
        self.assertIn("原文", report[0]["message"])
        self.assertIn("校改", report[1]["message"])

    def test_supersession_is_normal_but_explicit_overlap_needs_review(self):
        first = fact("a", 1, revealed=5)
        later = fact("b", 90, value="船长", status="pending")
        self.assertEqual(audit([later, first], []), [])
        self.assertEqual(audit([later, {**first, "until": 89}], []), [])
        for change in [{"until": 90}, {"revealed": 90}]:
            (issue,) = audit([later, {**first, **change}], [])
            self.assertEqual(issue["kind"], "conflict")
            self.assertEqual(set(issue["ids"]), {"a", "b"})

    def test_directed_relationships_and_viewers(self):
        link = fact("a", 0, kind="relationship", object="阿青", known_by=["小宁"])
        reverse = {
            **link,
            "id": "b",
            "subject": "阿青",
            "object": "九爷",
            "value": "好友",
        }
        different = {**link, "id": "c", "value": "亲属", "known_by": ["小雨"]}
        self.assertEqual(audit([link, reverse, different], []), [])
        for audience in [["小雨", "小宁"], []]:
            (issue,) = audit([link, reverse, {**different, "known_by": audience}], [])
            self.assertEqual(set(issue["ids"]), {"a", "c"})
            self.assertIn("关系", issue["message"])

    def test_aliases_respect_manual_snapshot_boundaries(self):
        cards = [
            {"id": "x", "chapter": 1, "name": "昭宁", "aliases": ["小九"]},
            {"id": "y", "chapter": 9, "name": "昭宁", "aliases": []},
            {"id": "z", "chapter": 9, "name": "九爷", "aliases": ["小九"]},
        ]
        self.assertEqual(audit([alias("a", 9)], cards), [])
        (issue,) = audit([alias("a", 8)], cards)
        self.assertEqual(issue["kind"], "alias")
        self.assertEqual(issue["ids"], ["a"])
        self.assertIn("小九", issue["message"])
        self.assertEqual(audit([alias("a", 8)], [{**cards[0], "stale": True}]), [])
        (issue,) = audit(
            [alias("a", 8)], [{"chapter": 5, "name": "小九", "aliases": []}]
        )
        self.assertEqual(issue["ids"], ["a"])

    def test_aliases_only_warn_about_the_actual_temporal_overlap(self):
        items = [
            alias("a", 1, until=2),
            alias("b", 3, subject="阿九", until=6),
            alias("c", 6, subject="昭宁", until=7),
            alias("d", 8),
            alias("e", 9, subject="驿长", known_by=["书童"]),
        ]
        (issue,) = audit(items, [])
        self.assertEqual(issue["kind"], "alias")
        self.assertEqual(set(issue["ids"]), {"b", "c", "d", "e"})

    def test_repeated_records_are_grouped_without_losing_changes(self):
        rows = [
            fact("a"),
            fact("b", 2, value="船主的女儿。"),
            fact("c", 5, status="pending"),
            fact("d", 6, value="船长"),
            fact("e", 9),
            fact("f", 10, known_by=["船主"]),
            fact("g", 11, kind="event"),
            fact("h", 12, kind="event"),
        ]
        (issue,) = audit(list(reversed(rows)), [])
        self.assertEqual(issue["kind"], "duplicate")
        self.assertEqual(issue["ids"], ["a", "b", "c"])

    def test_different_replacements_are_a_review_not_an_automatic_rule(self):
        entries = [
            edit("a", "I", chapter=2),
            edit("b", "Master", chapter=5, status="pending"),
            edit("c", "Sir", chapter=3, subject="阿青"),
        ]
        (issue,) = audit(entries, [])
        self.assertEqual(issue["kind"], "preference")
        self.assertEqual(set(issue["ids"]), {"a", "b"})
        entries[0]["until"] = 4
        self.assertEqual(audit(entries, []), [])

    def test_personal_and_global_rules_can_overlap(self):
        entries = [edit("a", "I"), edit("b", "Sir", subject="阿青")]
        self.assertEqual(audit(entries, []), [])
        entries.append(edit("c", "I", subject=""))
        (issue,) = audit(entries, [])
        self.assertEqual(set(issue["ids"]), {"b", "c"})

    def test_high_fan_in_alias_does_not_expand_to_all_pairs(self):
        items = [alias(str(i), i, subject=f"人物{i}") for i in range(3000)]
        (issue,) = audit(items, [])
        self.assertEqual(set(issue["ids"]), {row["id"] for row in items})


if __name__ == "__main__":
    unittest.main()
