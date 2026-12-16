"""Versions, source evidence and review barriers against real story databases."""

import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace
from test_story import FIRST

from novelkit import memory, storage, story, story_history


class VersionHistory(Workspace):
    def post(self, action, **body):
        version = story.book(self.work)["version"]
        return story.update(self.work, {"version": version, "action": action, **body})

    def add(self, data, *, approved=True):
        keys = []
        self.assertEqual(story.add_drafts(self.work, [data], inserted_ids=keys), 1)
        if approved:
            self.post("approve", ids=keys)
        return keys[0]

    def version(self, chapter, key, value, op="update", **fields):
        quote = f"九爷{value}。"
        self.chapter(chapter, quote)
        return {
            **FIRST,
            "chapter": chapter,
            "quote": quote,
            "value": value,
            "operation": op,
            "target_id": key,
            **fields,
        }

    def read(self, chapter):
        return {
            item["value"] for item in memory.select(self.work, chapter, "九爷").facts
        }

    def test_legacy_file_read_only_then_additive_upgrade_preserves_decisions(self):
        path = self.work / story.FILE
        rows = []
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                PRAGMA user_version=1;
                CREATE TABLE book (singleton INTEGER PRIMARY KEY, version TEXT, learning INTEGER, viewpoint TEXT);
                INSERT INTO book VALUES (1,'old',1,'九爷');
                CREATE TABLE facts (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, status TEXT, revealed INTEGER, payload TEXT);
            """)
            for i, status in enumerate(["approved", "pending", "rejected"]):
                item = story._prepare(self.work, {**FIRST, "value": status}, {})
                signature = story._digest(
                    json.dumps(item, ensure_ascii=False, sort_keys=True)
                )
                rows.append(
                    (
                        str(i) * 32,
                        signature,
                        status,
                        1,
                        json.dumps(item, ensure_ascii=False),
                    )
                )
            db.executemany("INSERT INTO facts VALUES (?,?,?,?,?)", rows)

        raw = path.read_bytes()
        before = story.book(self.work)
        self.assertEqual(path.read_bytes(), raw)
        self.assertTrue(before["learning"])
        self.assertEqual(before["viewpoint"], "九爷")
        self.assertEqual(before["version"], "old")
        self.assertEqual([i["revisions"] for i in before["items"]], [[], [], []])
        with story._database(self.work) as db:
            self.assertFalse(story_history.manual_ids(db))
        self.assertEqual(self.read(1), {"approved"})
        self.assertEqual(
            story.add_drafts(self.work, [{**FIRST, "value": "rejected"}]), 0
        )
        self.add(self.version(2, rows[0][0], "接任船长"))
        self.assertEqual(self.read(1), {"approved"})
        self.assertEqual(self.read(2), {"接任船长"})
        with story._database(self.work) as db:
            self.assertEqual(
                list(db.execute("SELECT * FROM facts WHERE revealed=1 ORDER BY id")),
                rows,
            )
        self.assertEqual(len({i["node_id"] for i in story.book(self.work)["items"]}), 1)

    def test_version_chain_replay_evidence_and_archive_undo(self):
        first = self.add({**FIRST, "topic": "职位"})
        self.add({**FIRST, "topic": "亲属", "value": "船主亲属"})
        second = self.add(
            self.version(2, first, "接任船长", revealed=3), approved=False
        )
        old = {FIRST["value"], "船主亲属"}
        self.assertEqual(self.read(4), old)
        self.post("approve", ids=[second])
        self.assertEqual(self.read(2), old)
        self.assertEqual(self.read(3), {"接任船长", "船主亲属"})
        third = self.add(self.version(4, second, "任船长兼领航员", "append"))
        self.add(self.version(5, third, "兼任领航员", "merge"))
        last = self.add(self.version(6, third, "不再任职", "archive"))
        book = story.book(self.work)
        self.assertFalse(book["issues"])
        versions = [i for i in book["items"] if i["topic"] == "职位"]
        self.assertEqual(len({i["node_id"] for i in versions}), 1)
        self.assertEqual([i["chapter"] for i in versions], [1, 2, 4, 5, 6])
        self.assertEqual(versions[3]["value"], "任船长兼领航员")
        self.assertEqual(versions[3]["quote"], "九爷兼任领航员。")
        self.assertEqual(self.read(5), {"任船长兼领航员", "船主亲属"})
        self.assertEqual(self.read(9), {"船主亲属"})
        with self.assertRaises(storage.Conflict):
            self.post("restore", ids=[third])
        self.post("reject", ids=[last])
        self.assertEqual(self.read(9), {"任船长兼领航员", "船主亲属"})
        self.post("restore", ids=[last])
        self.post("approve", ids=[last])
        self.assertEqual(self.read(9), {"船主亲属"})

    def test_viewpoints_and_expiry_mask_old_state(self):
        first = self.add({**FIRST, "known_by": ["林舟", "阿青"], "known_from": 2})
        data = self.version(
            3, first, "接任船长", known_by=["林舟"], known_from=5, until=6
        )
        for fields in ({"known_by": []}, {"known_by": ["阿明"]}, {"topic": "其他"}):
            with self.assertRaises(memory.MemoryInputError):
                story.add_drafts(self.work, [{**data, **fields}])
        second = self.add(data)
        self.post("settings", viewpoint="林舟")
        self.assertFalse(self.read(1))
        self.assertEqual(self.read(4), {FIRST["value"]})
        self.assertEqual(self.read(5), {"接任船长"})
        self.assertFalse(self.read(7))
        self.post("settings", viewpoint="阿青")
        self.assertEqual(self.read(9), {FIRST["value"]})
        with self.assertRaises(storage.Conflict):
            story.add_drafts(
                self.work, [self.version(7, second, "另谋高就", known_by=["林舟"])]
            )

    def test_proposal_rechecks_current_identity_target_and_source(self):
        first = self.add(FIRST)
        draft = self.version(2, first, "帮助林舟")
        for fields in ({"subject": "林舟"}, {"kind": "event"}, {"operation": "other"}):
            with self.assertRaises(memory.MemoryInputError):
                story.add_drafts(self.work, [{**draft, **fields}])
        second = self.add(draft, approved=False)
        other = self.add(self.version(3, first, "接任船长"), approved=False)
        keys = []
        with self.assertRaises(storage.Conflict):
            story.add_drafts(
                self.work,
                [{**FIRST, "value": "候选"}, self.version(4, other, "离开")],
                inserted_ids=keys,
            )
        self.assertEqual(keys, [])
        with self.assertRaises(storage.Conflict):
            self.post("approve", ids=[second, other])
        self.assertEqual(self.read(5), {FIRST["value"]})
        self.chapter(1, "九爷是船主的女儿。原文更改。")
        with self.assertRaises(storage.Conflict):
            self.post("approve", ids=[second])

    def test_manual_corrections_preserve_previous_snapshot_and_invalidate_drafts(self):
        data = self.post(
            "create", item=FIRST, chapter_version=storage.version(self.work, 1)
        )
        first = data["items"][0]["id"]
        self.post("approve", ids=[first])
        second = self.add(self.version(2, first, "任船长"), approved=False)
        self.post(
            "edit",
            id=first,
            changes={"value": "船主之女"},
            chapter_version=storage.version(self.work, 1),
        )
        after = self.post("approve", ids=[first])
        revisions = next(i for i in after["items"] if i["id"] == first)["revisions"]
        self.assertEqual(
            [r["action"] for r in revisions], ["create", "approve", "edit", "approve"]
        )
        self.assertEqual(revisions[2]["before"]["value"], FIRST["value"])
        self.assertEqual(revisions[2]["before"]["status"], "approved")
        with story._database(self.work) as db:
            self.assertEqual(story_history.manual_ids(db), {first})
        with self.assertRaises(storage.Conflict):
            self.post("approve", ids=[second])

    def test_merge_and_undo_restore_exact_pending_row(self):
        first = self.add(FIRST)
        raw = self.version(2, "", "船主之女", "create")
        key = self.add(raw, approved=False)
        with story._database(self.work, write=True) as db:
            original = db.execute("SELECT * FROM facts WHERE id=?", (key,)).fetchone()
            backup = story.merge_draft(self.work, db, key, first, actor="ai")
            story._change_status(self.work, db, "approve", [key], actor="ai")
        self.assertEqual(self.read(3), {FIRST["value"]})
        explicit = {**raw, "operation": "merge", "target_id": first}
        self.assertEqual(story.add_drafts(self.work, [raw, explicit]), 0)
        with story._database(self.work, write=True) as db:
            story._change_status(self.work, db, "restore", [key], actor="ai")
            story.unmerge_draft(db, key, *backup, actor="ai")
            self.assertNotIn(key, story_history.manual_ids(db))
            self.assertEqual(
                db.execute("SELECT * FROM facts WHERE id=?", (key,)).fetchone(),
                original,
            )

    def test_same_chapter_ordered_event_updates(self):
        quote = "九爷不再留在船上。"
        self.chapter(1, FIRST["quote"] + "\n" + quote)
        first = self.add({**FIRST, "kind": "event"})
        next_fact = {
            **FIRST,
            "kind": "event",
            "operation": "update",
            "target_id": first,
            "value": "离船",
        }
        with self.assertRaises(memory.MemoryInputError):
            story.add_drafts(self.work, [next_fact])
        self.add({**next_fact, "quote": quote, "paragraph": 2})
        self.assertEqual(self.read(1), {"离船"})
        self.assertFalse(story.book(self.work)["issues"])


if __name__ == "__main__":
    unittest.main()
