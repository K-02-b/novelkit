"""Version-aware AI decisions against on-disk story records."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace
from test_story import FIRST

from novelkit import memory, storage, story


class ReviewWrites(Workspace):
    def add(self, data, *, approved=False):
        ids = []
        self.assertEqual(story.add_drafts(self.work, [data], inserted_ids=ids), 1)
        if approved:
            self.human("approve", ids=ids)
        return ids[0]

    def human(self, action, **fields):
        story.update(
            self.work,
            {"action": action, "version": story.book(self.work)["version"], **fields},
        )

    def raw(self, key):
        with story._database(self.work) as db:
            return db.execute("SELECT * FROM facts WHERE id=?", (key,)).fetchone()

    def decide(self, key, operation, **kwargs):
        with story._database(self.work, write=True) as db:
            backup = story.revise_draft(self.work, db, key, operation, **kwargs)
            story._change_status(self.work, db, "approve", [key], actor="ai")
        return backup

    def undo(self, key, backup):
        with story._database(self.work, write=True) as db:
            story._change_status(self.work, db, "restore", [key], actor="ai")
            story.undo_revision(db, key, *backup)

    def values(self, n):
        return {item["value"] for item in memory.select(self.work, n, "九爷").facts}

    def test_correction_keeps_evidence_and_deduplicates_original_and_result(self):
        draft = {**FIRST, "value": "船主的儿子", "topic": "家庭"}
        key = self.add(draft)
        row = self.raw(key)
        backup = self.decide(key, "correct", value=FIRST["value"])
        self.assertEqual(self.values(1), {FIRST["value"]})
        (item,) = story.book(self.work)["items"]
        self.assertEqual(item["quote"], draft["quote"])
        self.assertEqual(item["id"], key)
        self.assertEqual(item["topic"], draft["topic"])
        self.assertEqual(item["revisions"][0]["actor"], "ai")
        self.assertEqual(item["revisions"][0]["before"]["value"], draft["value"])
        self.assertEqual(story.add_drafts(self.work, [draft, FIRST]), 0)
        self.undo(key, backup)
        self.assertEqual(self.raw(key), row)
        self.assertEqual(story.add_drafts(self.work, [draft]), 0)
        self.assertEqual(story.add_drafts(self.work, [FIRST]), 1)

    def test_update_append_archive_preserve_earlier_state_and_reverse_exactly(self):
        first = self.add(FIRST, approved=True)
        old = self.raw(first)
        target = first
        snapshots = []
        for chapter, (operation, value) in enumerate(
            (("update", "船长"), ("append", "船长兼领航员"), ("archive", "卸任")), 2
        ):
            with self.subTest(operation=operation):
                quote = f"九爷{value}。"
                self.chapter(chapter, quote)
                draft = {**FIRST, "chapter": chapter, "quote": quote, "value": value}
                key = self.add(draft)
                row = self.raw(key)
                backup = self.decide(key, operation, target_id=target)
                snapshots.append((key, row, backup))
                self.assertEqual(self.raw(first), old)
                self.assertEqual(
                    self.values(chapter), set() if operation == "archive" else {value}
                )
                explicit = {**draft, "operation": operation, "target_id": target}
                self.assertEqual(story.add_drafts(self.work, [draft, explicit]), 0)
                target = key
        self.assertEqual(self.values(1), {FIRST["value"]})
        self.assertEqual(self.values(2), {"船长"})
        self.assertEqual(self.values(3), {"船长兼领航员"})
        self.assertEqual(self.values(4), set())
        for key, row, backup in reversed(snapshots):
            self.undo(key, backup)
            self.assertEqual(self.raw(key), row)
        self.assertEqual(self.values(4), {FIRST["value"]})

    def test_linked_correction_keeps_target_and_only_undoes_its_own_snapshot(self):
        parent = self.add(FIRST, approved=True)
        self.chapter(2, "九爷成为船长。")
        draft = {
            **FIRST,
            "chapter": 2,
            "quote": "九爷成为船长。",
            "value": "船员",
            "operation": "update",
            "target_id": parent,
        }
        key = self.add(draft)
        original = self.raw(key)
        backup = self.decide(key, "update", target_id=parent, value="船长")
        revised = self.raw(key)
        self.assertEqual(self.values(2), {"船长"})
        self.assertEqual(
            story.add_drafts(self.work, [draft, {**draft, "value": "船长"}]), 0
        )
        wrong = {**json.loads(backup[0]), "topic": "其他"}
        with self.assertRaises(storage.Conflict):
            self.undo(key, (json.dumps(wrong), backup[1]))
        self.assertEqual(self.raw(key), revised)
        self.undo(key, backup)
        self.assertEqual(self.raw(key), original)
        self.assertEqual(self.decide(key, "update", target_id=parent), (None, None))

    def test_duplicate_correction_leaves_the_whole_record_unchanged(self):
        self.add(FIRST, approved=True)
        key = self.add({**FIRST, "value": "记错了"})
        before = story.book(self.work)
        with self.assertRaises(memory.MemoryInputError):
            self.decide(key, "correct", value=FIRST["value"])
        self.assertEqual(story.book(self.work), before)

    def test_existing_link_may_not_be_redirected_or_rebound_to_edited_parent(self):
        parent = self.add(FIRST, approved=True)
        self.chapter(2, "九爷成为船长。")
        linked = {
            **FIRST,
            "operation": "update",
            "chapter": 2,
            "target_id": parent,
            "value": "船长",
            "quote": "九爷成为船长。",
        }
        key = self.add(linked)
        for op, fields in [
            ("correct", {"value": "身份更正"}),
            ("archive", {"target_id": parent}),
            ("update", {"target_id": "invalid"}),
        ]:
            with self.assertRaises((memory.MemoryInputError, storage.Conflict)):
                self.decide(key, op, **fields)
        self.human(
            "edit",
            id=parent,
            changes={"value": "船主之女"},
            chapter_version=storage.version(self.work, 1),
        )
        self.human("approve", ids=[parent])
        with self.assertRaises(storage.Conflict):
            self.decide(key, "update", target_id=parent, value="成为新任船长")

    def test_reject_cross_topic_link_expired_sources_or_manually_edited_drafts(self):
        parent = self.add({**FIRST, "topic": "家庭"}, approved=True)
        self.chapter(2, "九爷成为船长。")
        draft = {**FIRST, "chapter": 2, "quote": "九爷成为船长。", "value": "船长"}
        key = self.add(draft)
        row = self.raw(key)
        for op, fields in [
            ("correct", {"value": "x"}),
            ("correct", {"value": "九爷\n船长"}),
            ("correct", {"value": "改" * 241}),
            ("correct", {"target_id": parent, "value": "新船长"}),
            ("update", {"target_id": parent}),
            ("merge", {"target_id": parent}),
            ("unknown", {}),
        ]:
            with self.assertRaises((memory.MemoryInputError, storage.Conflict)):
                self.decide(key, op, **fields)
            self.assertEqual(self.raw(key), row)
        self.chapter(2, draft["quote"] + "新内容。")
        with self.assertRaises(storage.Conflict):
            self.decide(key, "correct", value="新船长")
        self.chapter(2, draft["quote"])
        self.human("reject", ids=[key])
        self.human("restore", ids=[key])
        with self.assertRaises(storage.Conflict):
            self.decide(key, "correct", value="新船长")

    def test_old_merge_with_extraction_fingerprint_still_undoable(self):
        parent = self.add(FIRST, approved=True)
        self.chapter(2, FIRST["quote"])
        key = self.add({**FIRST, "chapter": 2})
        row = self.raw(key)
        backup = self.decide(key, "merge", target_id=parent)
        with story._database(self.work, write=True) as db:
            db.execute("DROP TABLE revision_sources")
            db.execute("UPDATE facts SET fingerprint=? WHERE id=?", (backup[1], key))
        self.undo(key, backup)
        self.assertEqual(self.raw(key), row)


if __name__ == "__main__":
    unittest.main()
