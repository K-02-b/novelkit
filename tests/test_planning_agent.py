"""Scripted model calls, real workspaces. No credentials or network."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_continuity import Workspace, response
from test_novelkit import FakeClient, FakeHTTPError
from test_story_review import fact
from test_story_tools import lookup

from novelkit import llm, memory, planning, storage, story, story_tools
from novelkit import planning_agent as agent

SELECTION = {"profile_id": "p", "profile_version": "v", "model": "reader"}
REVEAL = "九爷体内的三个意识首次同时醒来。"


def proposal(**changes):
    return {
        "entity": "九爷",
        "attribute": "意识构成",
        "truth": "三个意识共用身体",
        "established_from": 1,
        "revealed_at": 120,
        "reason": "第120章证实早期口吻变化是有意的",
        "rules": [
            {
                "start": 1,
                "end": 119,
                "scene": "对白",
                "instruction": "保留该人物反常的语气变化，不要擅自统一。",
            }
        ],
        "evidence": [{"chapter": 120, "paragraph": 1, "quote": REVEAL}],
        **changes,
    }


class Planning(Workspace):
    def setUp(self):
        super().setUp()
        self.chapter(120, REVEAL)

    def plan(self, targets=None, *, selection=SELECTION, **opts):
        return agent.plan(
            self.work,
            kind="character",
            selection=selection,
            targets=targets or [],
            **opts,
        )

    def test_discover_without_memory_future_proof_and_per_target_progress(self):
        files = set(self.work.iterdir())
        task = self.plan()
        self.assertEqual(task.pending, ["九爷"])
        self.assertEqual(task.estimate["chapters"], 2)
        self.assertEqual(task.estimate["max_calls"], story_tools.MAX_ATTEMPTS)
        self.assertEqual(set(self.work.iterdir()), files)
        self.assertEqual(task.estimate, self.plan().estimate)
        self.assertEqual(
            self.plan(["九爷", "无人知晓"]).estimate["unmatched"], ["无人知晓"]
        )
        client = FakeClient([response(plans=[proposal(status="approved")])])
        self.assertEqual(agent.run(task, client), 1)
        (call,) = client.chat.completions.calls
        self.assertEqual(call["model"], "reader")
        self.assertIn(REVEAL, call["messages"][1]["content"])
        (item,) = planning.book(self.work)["items"]
        self.assertEqual((item["status"], item["attribute"]), ("pending", "意识构成"))
        self.assertEqual(
            item["rules"][0]["instruction"], proposal()["rules"][0]["instruction"]
        )
        self.chapter(121, "海边出现了一座塔。")
        self.assertEqual(self.plan().estimate["skipped"], 1)
        self.assertFalse(self.plan(audit=True).pending)
        self.assertTrue(self.plan(force=True).pending)
        self.assertTrue(self.plan(selection={**SELECTION, "model": "reader2"}).pending)
        self.chapter(121, "九爷握住缆绳。")
        self.assertTrue(self.plan().pending)

    def test_fallback_finds_repeated_subject_and_avoids_shared_alias(self):
        self.chapter(1, "林舟推开门。")
        self.chapter(120, "林舟抬头。")
        self.assertEqual(self.plan().pending, ["林舟"])
        self.card(name="林舟", aliases=["阿九"])
        self.card(name="林北", aliases=["阿九"])
        self.assertEqual(self.plan().index.names("林舟"), ["林舟"])

    def test_legacy_approved_and_pending_are_distinct_and_read_only(self):
        self.card(facts="监护人")
        self.chapter(2, "九爷救了一个人。")
        ids = []
        quote = "九爷是船主的女儿。"
        story.add_drafts(
            self.work,
            [
                fact(quote, kind="identity", value="船主之女"),
                fact(quote, kind="event", value="线索甲"),
                fact(quote, kind="voice", value="已忽略乙"),
                fact("九爷救了一个人。", chapter=2, value="失效丙"),
            ],
            inserted_ids=ids,
        )
        for action, i in [("approve", 0), ("reject", 2)]:
            story.update(
                self.work,
                {
                    "action": action,
                    "ids": [ids[i]],
                    "version": story.book(self.work)["version"],
                },
            )
        self.chapter(2, "阿九现在叫小九。", "private translation")
        files = [self.work / p for p in (memory.FILE, story.FILE)]
        before = [p.read_bytes() for p in files]
        client = FakeClient([response(plans=[])])
        agent.run(self.plan(), client)
        raw = client.chat.completions.calls[0]["messages"][1]["content"]
        (row,) = json.loads(raw)["targets"]
        self.assertEqual(
            {r["value"]: r["status"] for r in row["memories"]},
            {"船主之女": "approved", "线索甲": "pending"},
        )
        self.assertEqual(row["aliases"], ["阿九"])
        self.assertIn("监护人", raw)
        self.assertIn("阿九现在叫小九。", raw)
        self.assertNotIn("private translation", raw)
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_native_tools_and_dependency_changes(self):
        self.chapter(8, "那条缆绳已断。\n船主看见了。")
        entity = lookup("get_entity")
        entity.choices[0].message.tool_calls[0].function.arguments = '{"name":"船主"}'
        client = FakeClient(
            [
                lookup("search_memory", query="缆绳"),
                lookup("get_context", id="8:1"),
                entity,
                response(plans=[proposal()]),
            ]
        )
        self.assertEqual(agent.run(self.plan(["九爷"]), client), 1)
        calls = client.chat.completions.calls
        self.assertEqual(
            {t["function"]["name"] for t in calls[0]["tools"]},
            {"search_memory", "get_context", "get_entity"},
        )
        self.assertIn("那条缆绳已断", calls[1]["messages"][-1]["content"])
        self.assertIn("船主看见了", calls[2]["messages"][-1]["content"])
        self.assertEqual(calls[3]["messages"][-1]["role"], "tool")
        self.assertFalse(self.plan(["九爷"]).pending)
        self.chapter(8, "一切如常。")
        self.assertTrue(self.plan(["九爷"]).pending)

    def test_json_fallback_and_optional_second_opinion(self):
        task = self.plan(audit=True)
        self.assertNotEqual(task.estimate["version"], self.plan().estimate["version"])
        self.assertEqual(task.estimate["max_calls"], story_tools.MAX_ATTEMPTS + 1)
        client = FakeClient(
            [
                FakeHTTPError("tools unsupported", 400),
                response(
                    queries=[{"name": "get_context", "arguments": {"id": "120:1"}}]
                ),
                response(
                    plans=[
                        proposal(
                            extra="untrusted",
                            rules=[{"start": 120, "instruction": "区分三个口吻。"}],
                        )
                    ]
                ),
                response(
                    reviews=[{"index": 0, "decision": "approve", "reason": "引文准确"}]
                ),
            ]
        )
        agent.run(task, client)
        calls = client.chat.completions.calls
        self.assertNotIn("tools", calls[1])
        self.assertIn(REVEAL, calls[2]["messages"][-1]["content"])
        audit = calls[3]["messages"][-1]["content"]
        self.assertNotIn("untrusted", audit)
        self.assertNotIn("digest", audit)
        self.assertEqual(planning.book(self.work)["items"][0]["status"], "approved")

    def test_out_of_scope_tools_quotes_and_objects_never_publish(self):
        self.chapter(11, "旁人的秘密。")
        unobserved = {"chapter": 11, "paragraph": 1, "quote": "旁人的秘密。"}
        for script in [
            [lookup("get_memory", id="abc")],
            [lookup("get_context", id="../120:1")],
            [lookup("search_memory", query="九爷")] * (story_tools.MAX_ROUNDS + 1),
            [response(plans=[proposal(entity="船主")])],
            [
                response(
                    plans=[
                        proposal(
                            evidence=[{"chapter": 1, "paragraph": 1, "quote": REVEAL}]
                        )
                    ]
                )
            ],
            [
                response(
                    plans=[
                        proposal(),
                        proposal(evidence=[*proposal()["evidence"], unobserved]),
                    ]
                )
            ],
        ]:
            with (
                self.subTest(script=script),
                self.assertRaises(memory.MemoryInputError),
            ):
                agent.run(self.plan(["九爷"]), FakeClient(script))
            self.assertFalse(planning.checkpoints(self.work, "character"))
            self.assertFalse(planning.book(self.work)["items"])

    def test_only_completed_batches_survive_failure(self):
        self.chapter(2, "船主、小九、无名氏")
        targets = ["九爷", "船主", "小九", "无名氏"]
        task = self.plan(targets)
        self.assertEqual(task.estimate["calls"], 2)
        with self.assertRaises(memory.MemoryInputError) as exc:
            agent.run(
                task,
                FakeClient(
                    [response(plans=[proposal()]), FakeHTTPError("SECRET", 401)]
                ),
            )
        self.assertNotIn("SECRET", str(exc.exception))
        self.assertEqual(self.plan(targets).pending, ["无名氏"])
        self.assertEqual(len(planning.book(self.work)["items"]), 1)

    def test_source_edit_during_audit_aborts_publication(self):
        def call(*args, **kwargs):
            if "审核员" in kwargs["messages"][0]["content"]:
                self.chapter(1, "已经改写。")
                return response(reviews=[])
            return response(plans=[proposal()])

        with (
            patch.object(llm, "call_chat", side_effect=call),
            self.assertRaises(storage.Conflict),
        ):
            agent.run(self.plan(audit=True), object())
        self.assertFalse(planning.checkpoints(self.work, "character"))
