"""Local model scripts exercise both tool protocols and the observer checkpoint."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_novelkit import FakeClient, FakeHTTPError, FakeResponse

from novelkit import config, observer, story, story_tools

OLD = {
    "chapter": 1,
    "paragraph": 1,
    "subject": "夏尔",
    "kind": "identity",
    "quote": "夏尔是学徒。",
    "value": "学徒",
    "topic": "职业",
}
NEW = {
    "paragraph": 1,
    "subject": "夏尔",
    "kind": "identity",
    "quote": "夏尔成为船长。",
    "value": "船长",
}


def answer(*facts):
    return FakeResponse(json.dumps({"facts": facts}))


def lookup(name="search_memory", **args):
    f = SimpleNamespace(name=name, arguments=json.dumps(args or {"query": "夏尔"}))
    response = FakeResponse()
    choice = response.choices[0]
    choice.finish_reason = "tool_calls"
    choice.message.tool_calls = [
        SimpleNamespace(id="call_1", type="function", function=f)
    ]
    return response


QUERY = FakeResponse(
    '{"queries":[{"name":"search_memory","arguments":{"query":"夏尔"}}]}'
)


class StoryToolsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name) / "海港"
        self.work.mkdir()
        for chapter, text in enumerate(
            ["夏尔是学徒。\n夏尔和阿九是朋友。", "夏尔成为船长。"], 1
        ):
            (self.work / f"{chapter}_origin.txt").write_text(text, encoding="utf-8")
        env = patch.dict(
            os.environ,
            {
                "NOVELKIT_WORKSPACE": temp.name,
                "API_PROTOCOL": "openai_chat",
                "API_MODEL": "observer-test",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        cfg = patch.object(config, "_ENV_LOADED", True)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.key = self.put(OLD)
        self.plan = observer.plan(self.work, start=2)

    def put(self, item, action="approve"):
        ids = []
        story.add_drafts(self.work, [item], inserted_ids=ids)
        if action:
            story.update(
                self.work,
                {
                    "version": story.book(self.work)["version"],
                    "action": action,
                    "ids": ids,
                },
            )
        return ids[0]

    def test_suggested_topic_does_not_resurrect_legacy_rejections(self):
        key = self.put(dict(NEW, chapter=2), "reject")
        client = FakeClient([answer(dict(NEW, topic="职业"))])
        self.assertEqual(observer.run(self.plan, client), 0)
        rows = {row["id"]: row for row in story.book(self.work)["items"]}
        self.assertEqual(set(rows), {key, self.key})
        self.assertEqual(rows[key]["status"], "rejected")

    def test_native_calls_and_pending_version(self):
        update = dict(
            NEW, operation="update", target_id=self.key, topic="忽略", status="approved"
        )
        client = FakeClient(
            [
                lookup(),
                lookup("get_evidence", id=self.key),
                answer(update, {"operation": "skip"}),
            ]
        )
        seen = []
        self.assertEqual(
            observer.run(
                self.plan, client, after_chapter=lambda n, ids: seen.append((n, ids))
            ),
            1,
        )
        first, second, last = client.chat.completions.calls
        self.assertEqual(len(first["tools"]), 7)
        self.assertEqual(
            json.loads(first["messages"][-1]["content"]), {"1": NEW["quote"]}
        )
        self.assertNotIn(OLD["quote"], str(second))
        self.assertEqual(last["messages"][-1]["role"], "tool")
        self.assertEqual(
            json.loads(last["messages"][-1]["content"])[0]["quote"], OLD["quote"]
        )
        item = next(r for r in story.book(self.work)["items"] if r["id"] != self.key)
        self.assertEqual(seen, [(2, [item["id"]])])
        self.assertEqual(
            (item["status"], item["topic"], item["target_id"]),
            ("pending", "职业", self.key),
        )

    def test_history_and_target_scope(self):
        key = self.put(dict(NEW, chapter=2, operation="update", target_id=self.key))
        rerun = story_tools.Session(story_tools.Index(self.work, 2))
        earlier = rerun.lookup("get_entity", {"name": "夏尔"})
        self.assertNotIn("船长", earlier)
        self.assertNotIn("current", earlier)
        self.assertIsNone(rerun.target(self.key, dict(NEW, object="")))
        session = story_tools.Session(story_tools.Index(self.work, 3))
        self.assertIsNone(session.target(key, dict(NEW, object="")))
        session.lookup("list_children", {"name": "夏尔", "kind": "identity"})
        history = session.lookup("get_history", {"id": key})
        self.assertNotIn("target_digest", history)
        self.assertEqual([r["value"] for r in json.loads(history)], ["船长", "学徒"])
        self.assertIsNone(session.target(self.key, dict(NEW, object="")))
        self.assertIsNone(session.target(key, dict(NEW, subject="阿九", object="")))
        self.assertEqual(session.target(key, dict(NEW, object=""))["id"], key)

    def test_only_seen_prior_targets_can_be_linked(self):
        session = story_tools.Session(story_tools.Index(self.work, 2))
        session.lookup("search_memory", {"query": "夏尔"})
        for operation in ("append", "archive", "merge", "update"):
            raw = dict(NEW, operation=operation, target_id=self.key)
            draft = observer._draft(raw, 2, {1: NEW["quote"]}, session)
            self.assertEqual(draft["operation"], operation)
            self.assertEqual(draft["target_id"], self.key)
        for operation in ("create", "overwrite", "approve", "UPDATE"):
            raw = dict(NEW, operation=operation, target_id=self.key)
            self.assertIsNone(observer._draft(raw, 2, {1: NEW["quote"]}, session))
        client = FakeClient([])
        for work, chapter in ((self.work.parent, 2), (self.work, 1)):
            with self.assertRaises(observer.Error):
                story_tools.invoke(
                    client,
                    "test",
                    "",
                    "",
                    work=work,
                    chapter=chapter,
                    usage={},
                    session=session,
                )
        self.assertFalse(client.chat.completions.calls)

    def test_no_future_hidden_rejected_or_stale_evidence(self):
        self.put(dict(NEW, chapter=2))
        self.put(dict(OLD, value="秘密", known_by=["阿九"]))
        self.put(dict(OLD, value="未公开", revealed=3))
        self.put(dict(OLD, value="已驳回"), action="reject")
        self.put(dict(OLD, value="线索"), action=None)
        session = story_tools.Session(story_tools.Index(self.work, 2))
        rows = json.loads(session.lookup("get_entity", {"name": "夏尔"}))
        self.assertEqual([r["value"] for r in rows], ["学徒", "线索"])
        self.assertNotIn("current", rows[1])
        self.assertIsNone(session.target(rows[1]["id"], dict(NEW, object="")))
        (self.work / "1_origin.txt").write_text("夏尔是工匠。", encoding="utf-8")
        session = story_tools.Session(story_tools.Index(self.work, 2))
        self.assertEqual(session.lookup("search_memory", {"query": "夏尔"}), "[]")

    def test_relations_budget_and_denied_arguments(self):
        self.put(
            dict(
                OLD,
                paragraph=2,
                kind="relationship",
                object="阿九",
                quote="夏尔和阿九是朋友。",
                value="朋友",
            )
        )
        session = story_tools.Session(story_tools.Index(self.work, 2))
        result = session.lookup("get_relations", {"name": "阿九", "other": "夏尔"})
        self.assertEqual(json.loads(result)[0]["value"], "朋友")
        size = len(result)
        for query in "夏尔学徒朋友阿九" * 2:
            size += len(session.lookup("search_memory", {"query": query}))
        self.assertLessEqual(size, story_tools.MAX_CHARS)
        for response in [
            lookup("delete"),
            lookup(query="夏尔", work="../"),
            lookup(query="夏尔", chapter=99),
            lookup(query="夏尔", offset=True),
        ]:
            with self.assertRaises(observer.Error):
                observer.run(self.plan, FakeClient([response]))
        self.assertFalse((self.work / observer.PROGRESS).exists())

    def test_json_adapters_and_native_downgrade(self):
        for protocol in (
            "agy",
            "codex",
            "openai_responses",
            "anthropic_messages",
            "openai_chat",
        ):
            rejected = (
                [
                    FakeHTTPError("unsupported tools", 400),
                    FakeHTTPError("response_format", 400),
                ]
                if protocol == "openai_chat"
                else []
            )
            with self.subTest(protocol=protocol):
                client = FakeClient([*rejected, QUERY, answer({"operation": "skip"})])
                client.protocol = protocol
                self.assertEqual(observer.run(self.plan, client), 0)
                first, last = client.chat.completions.calls[-2:]
                self.assertNotIn("tools", first)
                self.assertIn("queries", first["messages"][0]["content"])
                self.assertIn(self.key, last["messages"][-1]["content"])
                self.assertEqual(last["messages"][-1]["role"], "user")
                if rejected:
                    self.assertNotIn("response_format", last)

    def test_fail_closed_and_no_retry_on_auth(self):
        client = FakeClient([QUERY] * 6)
        with self.assertRaises(observer.Error):
            observer.run(self.plan, client)
        self.assertEqual(
            len(client.chat.completions.calls), self.plan.estimate["max_calls"]
        )
        client = FakeClient([FakeHTTPError("unsupported", 401)])
        with self.assertRaises(FakeHTTPError):
            observer.run(self.plan, client)
        self.assertEqual(len(client.chat.completions.calls), 1)
        bad = dict(NEW, operation="update", target_id="0" * 32)
        with self.assertRaises(observer.Error):
            observer.run(self.plan, FakeClient([answer(bad)]))
        self.assertFalse((self.work / observer.PROGRESS).exists())

    def test_checkpoint_precedes_followup(self):
        def failed(number, ids):
            self.assertEqual((number, len(ids)), (2, 1))
            self.assertFalse(observer.plan(self.work, start=2).pending)
            raise RuntimeError("review")

        with self.assertRaisesRegex(RuntimeError, "review"):
            observer.run(self.plan, FakeClient([answer(NEW)]), after_chapter=failed)
        self.assertFalse(observer.plan(self.work, start=2).pending)


if __name__ == "__main__":
    unittest.main()
