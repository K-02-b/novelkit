"""Bounded source-window lookups shared by review and its follow-up."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_story_tools import FakeClient, FakeHTTPError, FakeResponse, lookup

from novelkit import storage, story, story_tools

QUOTE = "夏尔发现自己成了“新手村boss”。"
FINAL = FakeResponse('{"reviews":[]}')


def ask(client, session, user="核对这条草稿"):
    return story_tools.invoke(
        client,
        "review",
        "核对上下文",
        user,
        work=session.index.work,
        chapter=session.index.chapter,
        usage={},
        session=session,
    )


class ReviewContext(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name) / "游戏"
        self.work.mkdir()
        self.origin = self.work / "0_origin.txt"
        self.line = "甲" * 1000 + QUOTE + "乙" * 1000
        self.origin.write_text(
            f"第一段。\n\n前句。\n{self.line}\n后句。\n最终段。",
            encoding="utf-8",
        )
        (self.work / "1_origin.txt").write_text("绝不能读到后章", encoding="utf-8")
        (self.work / "0_translated.txt").write_text("译稿不可读", encoding="utf-8")
        self.item = {
            "id": "draft",
            "kind": "identity",
            "chapter": 0,
            "paragraph": 3,
            "quote": QUOTE,
            "digest": story._digest(self.line),
        }
        self.index = story_tools.Index(self.work, 0)

    def session(self, **overrides):
        return story_tools.Session(
            self.index, evidence={"draft": {**self.item, **overrides}}
        )

    def test_first_chapter_native_context_and_same_session_followup(self):
        session = self.session()
        client = FakeClient([lookup("get_context", id="draft"), FINAL, FINAL])
        ask(client, session)
        first, last = client.chat.completions.calls
        self.assertIn("get_context", [t["function"]["name"] for t in first["tools"]])
        message = last["messages"][-1]
        self.assertEqual(message["role"], "tool")
        (window,) = json.loads(message["content"])
        self.assertEqual((window["before"], window["after"]), ("前句。", "后句。"))
        self.assertEqual(window["text"], "甲" * 240 + QUOTE + "乙" * 240)
        self.assertEqual((window["chapter"], window["paragraph"]), (0, 3))
        self.assertEqual([r["paragraph"] for r in window["passages"]], [1, 2, 3, 4, 5])
        self.assertIn("第一段。", message["content"])
        self.assertIn("最终段。", message["content"])
        self.assertNotIn("绝不能读到后章", message["content"])
        self.assertTrue(window["truncated"])
        self.assertEqual(session.passages[(0, 3)], {window["text"]})
        self.assertNotIn(self.line, session.passages[(0, 3)])
        self.assertNotIn("译稿", message["content"])
        self.assertNotIn("digest", message["content"])
        remaining = session.remaining
        self.assertEqual(session.context("draft"), window)
        ask(client, session, "再次核对")
        self.assertEqual(session.remaining, remaining)
        self.assertEqual(session.attempts, 3)
        self.assertIn(QUOTE, str(client.chat.completions.calls[-1]["messages"]))

    def test_json_tools_work_with_text_protocols_and_downgraded_chat(self):
        request = FakeResponse(
            '{"queries":[{"name":"get_context","arguments":{"id":"draft"}}]}'
        )
        for protocol in ("openai_chat", "anthropic_messages", "codex", "agy"):
            with self.subTest(protocol=protocol):
                fallback = (
                    [FakeHTTPError("unsupported tools", 400)]
                    if protocol == "openai_chat"
                    else []
                )
                client = FakeClient([*fallback, request, FINAL, FINAL])
                client.protocol = protocol
                session = self.session()
                ask(client, session)
                ask(client, session)
                first, last, followup = client.chat.completions.calls[-3:]
                self.assertNotIn("tools", first)
                self.assertIn("get_context(id)", first["messages"][0]["content"])
                self.assertIn(QUOTE, last["messages"][-1]["content"])
                self.assertNotIn("tools", followup)

    def test_only_selected_current_manuscript_drafts_are_eligible(self):
        session = self.session()
        self.assertEqual(session.lookup("get_context", {"id": "unknown"}), "[]")
        for extra in (
            {"work": "other"},
            {"chapter": 1},
            {"paragraph": 5},
            {"offset": True},
            {"offset": 1.1},
            {"radius": -1},
            {"radius": 21},
            {"radius": True},
            {"radius": "3"},
        ):
            with self.assertRaises(story_tools.Error):
                session.lookup("get_context", {"id": "draft", **extra})
        for change in ({"chapter": 1}, {"kind": "preference"}, {"status": "rejected"}):
            with self.assertRaises(story_tools.Error):
                self.session(**change).context("draft")
        with self.assertRaises(storage.Conflict):
            self.session(quote="引句不存在").context("draft")
        with self.assertRaises(storage.Conflict):
            self.session(digest="changed").context("draft")
        with self.assertRaises(story_tools.Error):
            story_tools.Session(self.index).lookup("get_context", {"id": "draft"})

    def test_centered_range_and_subsequent_pages_in_both_protocols(self):
        lines = [f"第{i}段。" for i in range(1, 38)]
        lines[17] = QUOTE
        self.origin.write_text("\n".join(lines), encoding="utf-8")
        for protocol in ("openai_chat", "codex"):
            with self.subTest(protocol=protocol):
                session = self.session(paragraph=18, digest=story._digest(QUOTE))
                args = [{}, {"offset": 11}, {"offset": -11}, {"radius": 14}]
                queries = []
                for options in args:
                    request = {"id": "draft", **options}
                    if protocol == "codex":
                        queries.append(
                            FakeResponse(
                                json.dumps(
                                    {
                                        "queries": [
                                            {
                                                "name": "get_context",
                                                "arguments": request,
                                            }
                                        ]
                                    }
                                )
                            )
                        )
                    else:
                        queries.append(lookup("get_context", **request))
                client = FakeClient([*queries, FINAL])
                client.protocol = protocol
                ask(client, session)
                first = client.chat.completions.calls[0]
                if protocol == "codex":
                    self.assertIn("radius", first["messages"][0]["content"])
                else:
                    spec = next(
                        row["function"]
                        for row in first["tools"]
                        if row["function"]["name"] == "get_context"
                    )
                    self.assertEqual(
                        set(spec["parameters"]["properties"]),
                        {"id", "offset", "radius"},
                    )
                for calls, (begin, end) in zip(
                    session.rounds, [(13, 23), (24, 34), (2, 12), (4, 32)], strict=True
                ):
                    (window,) = json.loads(calls[0][-1])
                    self.assertEqual(
                        window["passages"],
                        [
                            {"chapter": 0, "paragraph": i, "text": lines[i - 1]}
                            for i in range(begin, end + 1)
                        ],
                    )
                    self.assertFalse(window["truncated"])
                self.assertEqual(
                    sorted(session.passages), [(0, i) for i in range(2, 35)]
                )
                self.assertNotIn("绝不能读到后章", str(client.chat.completions.calls))

    def test_only_shown_excerpt_is_available_and_shift_does_not_wrap(self):
        session = self.session()
        for offset in (-3, 3):
            self.assertEqual(
                session.lookup("get_context", {"id": "draft", "offset": offset}), "[]"
            )
        self.assertIsNone(session.context("draft", limit=32))
        self.assertFalse(session.passages)
        single = session.context("draft", radius=0)
        self.assertEqual([r["paragraph"] for r in single["passages"]], [3])
        self.assertFalse(single["before"] or single["after"])
        self.assertEqual(set(session.passages), {(0, 3)})
        session.remaining = 60
        self.assertIsNone(session.context("draft", radius=20))
        self.assertEqual(set(session.passages), {(0, 3)})

    def test_stale_neighbor_symlink_and_replaced_book_fail_closed(self):
        session = self.session()
        session.context("draft")
        source = self.origin.read_text(encoding="utf-8")
        self.origin.write_text(source.replace("后句。", "原文变化"), encoding="utf-8")
        with self.assertRaises(storage.Conflict):
            session.verify()
        self.origin.unlink()
        self.origin.symlink_to(self.work / "1_origin.txt")
        with self.assertRaises(storage.Conflict):
            self.session()
        self.work.rename(self.work.parent / "old")
        self.work.mkdir()
        self.origin.write_text(source, encoding="utf-8")
        with self.assertRaises(storage.Conflict):
            session.verify()

    def test_followup_shares_the_tool_and_character_limits(self):
        keys = [f"id{n}" for n in range(8)]
        session = story_tools.Session(
            self.index, evidence={key: {**self.item, "id": key} for key in keys}
        )
        sections = [session.context(key) for key in keys]
        self.assertGreaterEqual(session.remaining, 0)
        self.assertLessEqual(
            len(story_tools._json([r for r in sections if r])), story_tools.REVIEW_CHARS
        )
        session = self.session()
        query = lookup("get_context", id="draft")
        client = FakeClient([query] * story_tools.MAX_ROUNDS + [FINAL, query])
        ask(client, session)
        with self.assertRaises(story_tools.Error):
            ask(client, session)
        self.assertNotIn("tools", client.chat.completions.calls[-1])
        client = FakeClient([FINAL] * (story_tools.MAX_ATTEMPTS + 1))
        session = self.session()
        for _ in range(story_tools.MAX_ATTEMPTS):
            ask(client, session)
        with self.assertRaises(story_tools.Error):
            ask(client, session)
        self.assertEqual(len(client.chat.completions.calls), story_tools.MAX_ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
