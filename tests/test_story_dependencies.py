"""Per-chapter memory reads, legacy fallback, and transactional invalidation."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace
from test_story_review import fact

from novelkit import observer, story, story_progress, story_tools
from novelkit import story_dependencies as deps

FIRST = fact("九爷是船主的女儿。", kind="identity", topic="身世")


class StoryDependencies(Workspace):
    def draft(self, **changes):
        ids = []
        story.add_drafts(self.work, [{**FIRST, **changes}], inserted_ids=ids)
        return ids[0]

    def complete(self, db, number, text, shown):
        self.chapter(number, text)
        digest, source = observer._source(self.work, number)
        story_progress.complete(db, number, digest, [])
        deps.record(self.work, db, number, digest, shown, source)

    def test_empty_book_and_reads_do_not_create_or_migrate_tables(self):
        with story._database(self.work) as db:
            self.assertEqual(deps.pending(db), {})
        self.assertFalse((self.work / story.FILE).exists())
        key = self.draft()
        old = (self.work / story.FILE).read_bytes()
        with story._database(self.work) as db:
            self.assertEqual(deps.pending(db), {})
            self.assertEqual(list(deps.items(db, [key, "missing"])), [key])
        self.assertEqual((self.work / story.FILE).read_bytes(), old)

    def test_only_reads_or_topic_hits_not_every_mention_of_the_hero(self):
        first = self.draft()
        other = self.draft(kind="event", topic="传闻", value="据说九爷来自东海")
        session = story_tools.Session(story_tools.Index(self.work, 2))
        session.lookup("search_memory", {"query": "身世"})
        self.assertEqual(list(session.shown), [first])
        with story._database(self.work, write=True) as db:
            self.complete(db, 2, "她默默离开了码头。", session.shown)
            self.complete(db, 3, "九爷走过码头。", {})
            self.complete(db, 4, "九爷谈起自己的身世。", {})
            self.complete(db, 5, "船长询问她的身世。", {})
            self.chapter(6, "九爷的身世仍是个谜。")  # not yet analyzed
            self.assertFalse(deps.pending(db))
            before = deps.items(db, [first])
            story._change_status(self.work, db, "approve", [first])
            deps.changed(self.work, db, before, deps.items(db, [first]))
            queue = deps.pending(db)
            self.assertEqual(set(queue), {2, 4})
            for tokens in queue.values():
                self.assertEqual(set(tokens), {first})
                self.assertNotIn(other, tokens)
        with story._database(self.work) as db:
            self.assertEqual(deps.pending(db), queue)
            self.assertEqual(deps.items(db, [other])[other]["status"], "pending")

    def test_additive_review_reads_require_analyzed_chapters(self):
        first = self.draft()
        second = self.draft(kind="event", topic="灯塔", value="九爷远赴灯塔")
        with story._database(self.work, write=True) as db:
            deps.record_reads(db, 2, [first], work=self.work)
            self.assertFalse(story_progress._exists(db, "observer_reads"))
            before = deps.items(db, [first, second])
            self.complete(db, 2, "天亮了。", {first: before[first]})
            deps.record_reads(db, 2, [second, second])
            self.chapter(3, "夜幕降临。")
            digest = observer._source(self.work, 3)[0]
            (self.work / observer.PROGRESS).write_text(json.dumps({3: digest}))
            deps.record_reads(db, 3, [second], work=self.work)
            story._change_status(self.work, db, "approve", [first, second])
            deps.changed(self.work, db, before, deps.items(db, before))
            queue = deps.pending(db)
            self.assertEqual(set(queue[2]), {first, second})
            self.assertEqual(list(queue[3]), [second])

    def test_same_explicit_topic_even_if_later_chapter_uses_different_terms(self):
        key = self.draft()
        line = "九爷谈到往事。"
        self.chapter(2, line)
        later = self.draft(chapter=2, quote=line, value="九爷谈到往事")
        with story._database(self.work, write=True) as db:
            self.complete(db, 2, line, {})
            before = deps.items(db, [key])
            self.assertFalse(deps.related(before[key], line))
            story._change_status(self.work, db, "approve", [key])
            after = deps.items(db, [key])
            deps.changed(self.work, db, before, after)
            self.assertEqual(list(deps.pending(db)[2]), [key])
            deps.finish(db, 2, deps.pending(db)[2])
            linked = deps.items(db, [later])
            story._change_status(self.work, db, "reject", [later])
            deps.changed(self.work, db, linked, deps.items(db, [later]))
            deps.changed(self.work, db, after, before)
            self.assertFalse(deps.pending(db))

    def test_published_tool_read_tracks_live_approval_without_a_new_draft(self):
        key = self.draft()
        self.chapter(2, "她从未提及此事。", "Untouched.")
        self.chapter(3, "九爷安静地走上甲板。")
        task = observer.plan(
            self.work,
            start=2,
            selection={"profile_id": "test", "profile_version": "1", "model": "local"},
        )

        def analyze(*args, chapter, session, **kwargs):
            if chapter == 2:
                session.lookup("search_memory", {"query": "身世"})
                story.update(
                    self.work,
                    {
                        "action": "approve",
                        "version": story.book(self.work)["version"],
                        "ids": [key],
                    },
                )
            else:
                self.assertEqual(session.index.current[key]["status"], "approved")
            return {"facts": []}

        with patch.object(story_tools, "invoke", side_effect=analyze):
            self.assertEqual(observer.run(task, object()), 0)
        book = story.book(self.work)
        self.assertEqual(book["items"][0]["status"], "approved")
        self.assertEqual(book["recheck_chapters"], [2])
        self.assertEqual((self.work / "2_translated.txt").read_text(), "Untouched.")

    def test_inflight_change_and_stale_acknowledgement(self):
        key = self.draft()
        with story._database(self.work, write=True) as db:
            shown = deps.items(db, [key])
            story._change_status(self.work, db, "approve", [key])
            approved = deps.items(db, [key])
            deps.changed(self.work, db, shown, approved)
            self.assertFalse(deps.pending(db))
            self.complete(db, 2, "她默默离开。", shown)
            first = deps.pending(db)[2]
            self.assertEqual(list(first), [key])
            story._change_status(self.work, db, "reject", [key])
            rejected = deps.items(db, [key])
            deps.changed(self.work, db, approved, rejected)
            second = deps.pending(db)[2]
            self.assertNotEqual(first, second)
            deps.finish(db, 2, first)
            self.assertEqual(deps.pending(db)[2], second)
            deps.finish(db, 2, second)
            self.assertFalse(deps.pending(db))
            deps.changed(self.work, db, rejected, rejected)
            self.assertFalse(deps.pending(db))

    def test_reanalysis_replaces_edges_and_queue_in_one_transaction(self):
        key = self.draft()
        with story._database(self.work, write=True) as db:
            shown = deps.items(db, [key])
            self.complete(db, 2, "她默默离开。", shown)
            story._change_status(self.work, db, "approve", [key])
            current = deps.items(db, [key])
            deps.changed(self.work, db, shown, current)
            queue = deps.pending(db)
            self.assertIn(2, queue)
        with (
            self.assertRaises(RuntimeError),
            story._database(self.work, write=True) as db,
        ):
            self.complete(db, 2, "她默默离开。", {})
            self.assertFalse(deps.pending(db))
            raise RuntimeError("interrupted")
        with story._database(self.work, write=True) as db:
            self.assertEqual(deps.pending(db), queue)
            self.complete(db, 2, "她默默离开。", {})
            deps.changed(self.work, db, current, shown)
            self.assertFalse(deps.pending(db))

    def test_legacy_fallback_skips_changed_missing_and_unrelated_files(self):
        key = self.draft()
        chapters = {}
        for n in range(2, 8):
            self.chapter(n, "九爷谈起身世。" if n < 5 else "九爷踏上归途。")
            chapters[n] = observer._source(self.work, n)[0]
        path = self.work / observer.PROGRESS
        path.write_text(json.dumps(chapters))
        self.chapter(3, "九爷的身世已经揭开。")
        (self.work / "4_origin.txt").unlink()
        with story._database(self.work, write=True) as db:
            before = deps.items(db, [key])
            story._change_status(self.work, db, "approve", [key])
            after = deps.items(db, [key])
            deps.changed(self.work, db, before, after)
            self.assertEqual(list(deps.pending(db)), [2])
            deps.finish(db, 2, deps.pending(db)[2])
            with patch.object(observer, "_source", wraps=observer._source) as read:
                deps.changed(self.work, db, after, before)
            self.assertEqual(list(deps.pending(db)), [2])
            self.assertEqual({call.args[1] for call in read.call_args_list}, {2, 3, 4})
        self.assertEqual(path.read_text(), json.dumps(chapters))
        self.assertEqual(story.book(self.work)["items"][0]["status"], "approved")

    def test_legacy_dates_viewpoint_and_preferences_are_respected(self):
        key = self.draft(revealed=2, known_by=["阿九"], known_from=3, until=4)
        with story._database(self.work, write=True) as db:
            for chapter in range(2, 6):
                self.complete(db, chapter, "九爷谈起身世。", {})
            before = deps.items(db, [key])
            story._change_status(self.work, db, "approve", [key])
            after = deps.items(db, [key])
            deps.changed(self.work, db, before, after)
            self.assertFalse(deps.pending(db))
            db.execute("UPDATE book SET viewpoint='阿九'")
            deps.changed(self.work, db, {}, {key: dict(after[key], kind="preference")})
            self.assertFalse(deps.pending(db))
            deps.changed(self.work, db, before, after)
            self.assertEqual(list(deps.pending(db)), [4])

    def test_nonliteral_topics_require_specific_corroboration(self):
        row = dict(FIRST, object="", topic="")
        self.assertTrue(deps.related(row, "九爷，又是那个船主的女儿。"))
        self.assertFalse(deps.related(row, "九爷走过码头。"))
        self.assertTrue(deps.related(dict(row, object="阿九"), "九爷叫住阿九。"))
        self.assertTrue(deps.related(dict(row, value="学徒"), "九爷仍是个学徒。"))
