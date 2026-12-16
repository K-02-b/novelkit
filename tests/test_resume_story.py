"""Linked extraction/review recovery, using real book files and SQLite."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace
from test_story_review import fact

from novelkit import observer, storage, story, story_progress, story_review, story_tools

MODEL = {"profile_id": "story", "profile_version": "profile-v1", "model": "reader"}
FIRST = fact("九爷是船主的女儿。", kind="identity")
SECOND = fact("九爷出海。", chapter=2)


class ResumeStory(Workspace):
    def plan(self, **kwargs):
        return observer.plan(
            self.work, **{"selection": MODEL, "linked": True, **kwargs}
        )

    def manual(self, action, **kwargs):
        story.update(
            self.work,
            {"action": action, "version": story.book(self.work)["version"], **kwargs},
        )

    def interrupted(self, *rows, **options):
        with (
            patch.object(story_tools, "invoke", return_value={"facts": list(rows)}),
            self.assertRaisesRegex(RuntimeError, "cancel"),
        ):
            observer.run(
                self.plan(**options),
                object(),
                after_chapter=Mock(side_effect=RuntimeError("cancel")),
            )

    def test_legacy_progress_and_manual_records_never_enter_the_linked_queue(self):
        initial = self.plan()
        self.assertFalse((self.work / story.FILE).exists())
        path = self.work / observer.PROGRESS
        path.write_text(json.dumps(initial.pending))
        old = [FIRST, dict(FIRST, value="忽略"), dict(FIRST, value="保留")]
        ids = []
        story.add_drafts(self.work, old, inserted_ids=ids)
        self.manual("reject", ids=[ids[1]])
        self.manual("approve", ids=[ids[2]])
        before = (self.work / story.FILE).read_bytes()
        task = self.plan()
        self.assertFalse(task.pending or task.resume)
        self.assertEqual((self.work / story.FILE).read_bytes(), before)
        self.interrupted(*old, dict(FIRST, value="新提取"), force=True)
        task = self.plan()
        self.assertEqual(len(task.resume[1]), 1)
        self.assertTrue(set(ids).isdisjoint(task.resume[1]))
        self.assertFalse(self.plan(linked=False).resume)
        statuses = {r["id"]: r["status"] for r in story.book(self.work)["items"]}
        self.assertEqual(
            [statuses[k] for k in ids], ["pending", "rejected", "approved"]
        )

    def test_only_unreviewed_ids_resume_before_the_next_chapter(self):
        quotes = [f"九爷到达第{i}个港口。" for i in range(1, 10)]
        self.chapter(1, "\n".join(quotes))
        self.chapter(2, SECOND["quote"])
        drafts = [fact(q, paragraph=n) for n, q in enumerate(quotes, 1)]
        self.interrupted(*drafts)
        task = self.plan()
        self.assertEqual(
            (
                task.estimate["resume_chapters"],
                task.estimate["resume_drafts"],
                task.estimate["resume_calls"],
            ),
            (1, 9, 2),
        )
        self.assertEqual(list(task.pending), [2])
        self.assertFalse(self.plan(start=2).resume)
        self.assertNotEqual(
            self.plan(start=1).estimate["version"], task.estimate["version"]
        )

        def partially_review(*args, **kwargs):
            items = json.loads(args[3])["drafts"]
            if len(items) == 1:
                raise RuntimeError("provider failure")
            return {
                "reviews": [
                    {"id": row["id"], "decision": "pending", "reason": "需核对航线"}
                    for row in items
                ]
            }

        def review(chapter, keys):
            story_review.run(
                self.work,
                object(),
                "reviewer",
                mode="smart",
                start=chapter,
                end=chapter,
                ids=keys,
            )

        with (
            patch.object(story_tools, "invoke", side_effect=partially_review),
            self.assertRaises(observer.Error),
        ):
            observer.run(task, object(), after_chapter=review)
        resume = self.plan()
        self.assertNotEqual(task.estimate["version"], resume.estimate["version"])
        self.assertEqual(resume.resume, {1: [task.resume[1][-1]]})
        self.assertEqual(resume.estimate["resume_calls"], 1)
        history = story.book(self.work)["review_batches"]
        self.assertEqual(history[0]["pending"], 8)
        self.manual("undo_review", batch_id=history[0]["id"])
        self.assertEqual(self.plan().resume, resume.resume)

        calls = []

        def follow(chapter, ids):
            calls.append(("review", chapter))
            self.manual("approve", ids=ids)

        def extract(*args, chapter, session, **kwargs):
            calls.append(("extract", chapter))
            self.assertIn(resume.resume[1][0], session.index.current)
            return {"facts": [SECOND]}

        with patch.object(story_tools, "invoke", side_effect=extract):
            self.assertEqual(observer.run(resume, object(), after_chapter=follow), 1)
        self.assertEqual(calls, [("review", 1), ("extract", 2), ("review", 2)])
        self.assertFalse(self.plan().pending or self.plan().resume)

    def test_previously_estimated_ids_may_shrink_but_never_expand(self):
        self.interrupted(FIRST, dict(FIRST, value="乙"), dict(FIRST, value="丙"))
        task = self.plan()
        a, b, c = task.resume[1]
        self.manual("approve", ids=[a])
        self.manual("restore", ids=[a])
        self.manual(
            "edit",
            id=b,
            changes={"value": "人工改写"},
            chapter_version=storage.version(self.work, 1),
        )
        self.assertEqual(self.plan().resume, {1: [c]})
        self.interrupted(dict(FIRST, value="后来的任务"), force=True)
        later = self.plan().resume[1][-1]
        follow = Mock()
        self.assertEqual(observer.run(task, None, after_chapter=follow), 0)
        follow.assert_called_once_with(1, [c])
        self.assertEqual(self.plan().resume, {1: [later]})

    def test_checkpoint_is_atomic_and_survives_a_missing_json_mirror(self):
        follow = Mock()
        with patch.object(story_tools, "invoke", return_value={"facts": [FIRST]}):
            with (
                patch.object(story_progress, "complete", side_effect=RuntimeError),
                self.assertRaises(RuntimeError),
            ):
                observer.run(self.plan(), object(), after_chapter=follow)
            self.assertFalse(story.book(self.work)["items"])
            self.assertIn(1, self.plan().pending)
            with (
                patch.object(observer.text, "write_text_atomic", side_effect=OSError),
                self.assertRaises(OSError),
            ):
                observer.run(self.plan(), object(), after_chapter=follow)
        follow.assert_not_called()
        self.assertFalse((self.work / observer.PROGRESS).exists())
        task = self.plan()
        self.assertFalse(task.pending)
        self.assertEqual(task.estimate["calls"], 0)
        self.assertEqual(len(task.resume[1]), 1)
        observer.run(task, None, after_chapter=follow)
        follow.assert_called_once_with(1, task.resume[1])
        self.assertFalse(self.plan().resume)

    def test_long_chapter_stages_validated_parts_without_publishing(self):
        source = FIRST["quote"] + "雾" * observer.MAX_CHARS
        self.chapter(1, source)
        follow = Mock()
        with (
            patch.object(
                story_tools,
                "invoke",
                side_effect=[
                    {"facts": [dict(FIRST, extra="raw-secret")], "debug": "raw-reply"},
                    RuntimeError,
                ],
            ),
            self.assertRaises(RuntimeError),
        ):
            observer.run(self.plan(), object(), after_chapter=follow)
        self.assertFalse(story.book(self.work)["items"])
        self.assertFalse((self.work / observer.PROGRESS).exists())
        content = (self.work / story.FILE).read_bytes()
        for secret in (b"raw-secret", b"raw-reply", b"profile-v1", source.encode()):
            self.assertNotIn(secret, content)
        self.assertEqual(
            self.plan(selection=dict(MODEL, model="other")).estimate["cached_calls"], 0
        )
        self.chapter(1, source + "。")
        self.assertEqual(self.plan().estimate["cached_calls"], 0)
        self.chapter(1, source)
        self.assertEqual(self.plan().estimate["cached_calls"], 1)
        with patch.object(story_tools, "invoke", return_value={"facts": []}) as ask:
            self.assertEqual(
                observer.run(self.plan(), object(), after_chapter=follow), 1
            )
        self.assertEqual(ask.call_count, 1)
        follow.assert_called_once()
        self.assertEqual(story.book(self.work)["items"][0]["value"], FIRST["value"])
        self.assertFalse(self.plan().pending or self.plan().resume)

    def test_changed_chapter_is_paused_without_overwriting_other_work(self):
        self.chapter(2, SECOND["quote"])

        def changed(*args, chapter, **kwargs):
            if chapter == 1:
                self.chapter(1, "已修改")
                return {"facts": [FIRST]}
            return {"facts": [SECOND]}

        follow = Mock()
        with (
            patch.object(story_tools, "invoke", side_effect=changed),
            self.assertRaisesRegex(storage.Conflict, "第 1 章"),
        ):
            observer.run(self.plan(), object(), after_chapter=follow)
        self.assertEqual(follow.call_args.args[0], 2)
        self.assertEqual(list(self.plan().pending), [1])
        self.assertEqual(
            [row["chapter"] for row in story.book(self.work)["items"]], [2]
        )

    def test_replaced_book_always_stops_before_another_request(self):
        self.chapter(2, SECOND["quote"])

        def replaced(*args, **kwargs):
            self.work.rename(self.root / "旧书")
            self.work.mkdir()
            self.chapter(2, SECOND["quote"])
            return {"facts": []}

        with (
            patch.object(story_tools, "invoke", side_effect=replaced) as ask,
            self.assertRaisesRegex(storage.Conflict, "作品目录"),
        ):
            observer.run(self.plan(), object(), after_chapter=Mock())
        self.assertEqual(ask.call_count, 1)
        self.assertFalse((self.work / story.FILE).exists())

    def test_source_edit_during_review_only_pauses_the_affected_chapter(self):
        self.chapter(2, SECOND["quote"])
        self.interrupted(FIRST)

        def answer(*args, chapter, session, **kwargs):
            if chapter == 1:
                self.chapter(1, "内容已改写。")
                return {
                    "reviews": [
                        {"id": key, "decision": "approve", "reason": "原句明确"}
                        for key in session.evidence
                    ]
                }
            self.assertEqual(session.lookup("search_memory", {"query": "九爷"}), "[]")
            return {"facts": []}

        def review(chapter, ids):
            story_review.run(
                self.work,
                object(),
                "reviewer",
                mode="smart",
                start=chapter,
                end=chapter,
                ids=ids,
            )

        with (
            patch.object(story_tools, "invoke", side_effect=answer),
            self.assertRaisesRegex(storage.Conflict, "第 1 章"),
        ):
            observer.run(self.plan(), object(), after_chapter=review)
        self.assertEqual(list(self.plan().pending), [1])
        self.assertFalse(self.plan().resume)
        self.assertEqual(story.book(self.work)["items"][0]["status"], "pending")

    def test_modified_target_does_not_publish_a_stale_successor(self):
        ids = []
        story.add_drafts(self.work, [FIRST], inserted_ids=ids)
        self.manual("approve", ids=ids)
        self.chapter(2, SECOND["quote"])
        self.chapter(3, "数年后。")

        def extract(*args, chapter, session, **kwargs):
            if chapter == 2:
                session.lookup("search_memory", {"query": "九爷"})
                self.manual("reject", ids=ids)
                return {
                    "facts": [
                        dict(
                            SECOND,
                            kind="identity",
                            operation="update",
                            target_id=ids[0],
                        )
                    ]
                }
            return {"facts": []}

        with (
            patch.object(story_tools, "invoke", side_effect=extract),
            self.assertRaisesRegex(storage.Conflict, "第 2 章"),
        ):
            observer.run(self.plan(start=2), object(), after_chapter=Mock())
        self.assertEqual(list(self.plan(start=2).pending), [2])
        self.assertEqual(
            [r["status"] for r in story.book(self.work)["items"]], ["rejected"]
        )

    def test_interrupted_part_requires_fresh_cited_evidence(self):
        ids = []
        story.add_drafts(self.work, [FIRST], inserted_ids=ids)
        self.manual("approve", ids=ids)
        self.chapter(2, SECOND["quote"] + "雾" * observer.MAX_CHARS)

        def cancel(*args, session, **kwargs):
            if json.loads(args[3])["1"].startswith(SECOND["quote"]):
                session.lookup("search_memory", {"query": "九爷"})
                return {"facts": [SECOND]}
            raise RuntimeError

        with (
            patch.object(story_tools, "invoke", side_effect=cancel),
            self.assertRaises(RuntimeError),
        ):
            observer.run(self.plan(start=2), object(), after_chapter=Mock())
        self.chapter(1, "前文已修改。")
        with patch.object(story_tools, "invoke", return_value={"facts": []}) as ask:
            self.assertEqual(
                observer.run(self.plan(start=2), object(), after_chapter=Mock()), 0
            )
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(len(story.book(self.work)["items"]), 1)
