"""Script full reviews against real novel files; no network or live model."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_continuity import Workspace, response
from test_novelkit import FakeClient, FakeHTTPError, FakeResponse
from test_planning_agent import REVEAL, proposal
from test_story_review import fact
from test_story_tools import lookup

from novelkit import llm, planning, review_search, storage, story, story_tools
from novelkit import planning_full_review as full

VOTE = {
    "index": 0,
    "decision": "approve",
    "reason": "译法不提前揭示真相",
    "evidence": [0],
}


class FullReview(Workspace):
    def setUp(self):
        super().setUp()
        self.chapter(120, REVEAL)

    def prepare(self, kind, *rows):
        planning.publish(self.work, kind=kind, model="legacy", plans=rows, completed={})
        with planning._database(self.work) as db:
            return full.Index(self.work, kind), planning._records(db, kind)

    def test_early_term_verified_with_future_source_and_rag(self):
        first = "第一份禁忌之力，名为【不死】。"
        reveal = "不死意味着死亡后仍可复活。"
        self.chapter(272, first)
        self.chapter(311, "夏尔指着骸骨。\n" + reveal)
        self.global_file.write_text(
            json.dumps({"fixed_terms": {"不死": "Immortality", "别书": "private"}})
        )
        index, plans = self.prepare(
            "term",
            {
                "entity": "不死",
                "context": "",
                "truth": "禁忌之力使人死后复活",
                "established_from": 272,
                "revealed_at": 311,
                "rules": [{"start": 272, "translation": "Immortality"}],
                "evidence": [
                    {"chapter": 272, "paragraph": 1, "quote": first},
                    {"chapter": 311, "paragraph": 2, "quote": reveal},
                ],
            },
        )
        self.assertEqual(planning._review(plans[0], VOTE, "")["decision"], "pending")
        client = FakeClient(
            [
                lookup("search_source", query="复活", scope="future"),
                lookup("read_passage", chapter=311, paragraph=2),
                lookup("search_rag", query="死亡后"),
                response(reviews=[{**VOTE, "evidence": [0, 1]}]),
            ]
        )
        with patch.object(review_search.Corpus, "_vectors", return_value=[]):
            (vote,) = full.review(client, "critic", index, plans, {})
        self.assertEqual(vote["decision"], "approve")
        self.assertEqual(vote["evidence"], [0, 1])
        calls = client.chat.completions.calls
        self.assertEqual(calls[0]["model"], "critic")
        self.assertIn("全自动审核", calls[0]["messages"][0]["content"])
        data = json.loads(calls[0]["messages"][1]["content"])
        self.assertTrue(data["targets"][0]["glossary"]["entries"][0]["locked"])
        self.assertNotIn("private", str(calls))
        self.assertNotIn("digest", str(calls))
        self.assertIn(reveal, calls[1]["messages"][-1]["content"])
        self.assertIn("夏尔指着骸骨", calls[2]["messages"][-1]["content"])
        self.assertIn(reveal, calls[3]["messages"][-1]["content"])
        self.assertEqual(planning.book(self.work)["items"][0]["status"], "pending")

    def test_character_tool_lookups_and_bounded_correction(self):
        self.global_file.write_text(json.dumps({"fixed_terms": {"九爷": "Nine"}}))
        story.add_drafts(
            self.work, [fact("九爷是船主的女儿。", topic="家世", kind="identity")]
        )
        index, plans = self.prepare(
            "character",
            proposal(),
            proposal(attribute="习惯"),
            proposal(attribute="语气"),
        )
        approved = {("character", "九爷"): [proposal(attribute="不轻易许诺")]}
        revised = {
            "start": 1,
            "start_paragraph": 2,
            "end": 119,
            "viewpoint": "九爷",
            "scene": "独处",
            "instruction": "保持口吻变化，不提前揭示原因。",
        }
        client = FakeClient(
            [
                FakeHTTPError("tools unsupported", 400),
                response(
                    queries=[
                        {
                            "name": "list_children",
                            "arguments": {"name": "九爷", "kind": "identity"},
                        },
                        {"name": "get_context", "arguments": {"id": "1:1"}},
                        {"name": "get_entity", "arguments": {"name": "九爷"}},
                        {"name": "search_memory", "arguments": {"query": "家世"}},
                    ]
                ),
                response(
                    reviews=[
                        {**VOTE, "index": 2, "decision": "reject"},
                        {"index": 1, "decision": "pending", "reason": "原文未明确"},
                        {**VOTE, "decision": "revise", "rules": [revised]},
                    ]
                ),
            ]
        )
        result = full.review(client, "critic", index, plans, approved)
        self.assertEqual(
            [r["decision"] for r in result], ["revise", "pending", "reject"]
        )
        self.assertEqual(result[0]["rules"][0], {**revised, "end_paragraph": None})
        calls = client.chat.completions.calls
        raw = calls[0]["messages"][1]["content"]
        self.assertIn("不轻易许诺", raw)
        self.assertIn("Nine", raw)
        self.assertNotIn("tools", calls[1])
        looked_up = calls[-1]["messages"][-1]["content"]
        self.assertIn("家世", looked_up)
        self.assertIn("她接过缆绳", looked_up)
        self.assertIn("pending", looked_up)
        self.assertNotIn("shipowner", str(calls))

    def test_invalid_reply_or_failed_call_never_exposes_private_data(self):
        index, plans = self.prepare("character", proposal())
        before = (self.work / planning.FILE).read_bytes()
        revision = {**VOTE, "decision": "revise"}
        scripts = [
            [FakeHTTPError("SECRET", 401)],
            [response(reviews=[VOTE, VOTE])],
            [lookup("get_memory", id="outside")],
            [lookup("read_passage", chapter=120, paragraph=1)]
            * (story_tools.MAX_ROUNDS + 1),
        ]
        for changes in [
            {"index": True},
            {"index": 1},
            {"evidence": [1]},
            {"evidence": [False]},
            {"evidence": []},
            {"entity": "旁人"},
            {"reason": "sk-SECRET"},
            {"decision": "restore"},
            {"decision": "revise"},
            {
                **revision,
                "rules": [{"start": 1, "instruction": "一律如此", "aliases": []}],
            },
            {
                **revision,
                "rules": [
                    {"start": 1, "start_paragraph": 8, "instruction": "段落不存在"}
                ],
            },
            {**revision, "rules": [{"start": 1, "instruction": "sk-SECRET"}]},
        ]:
            scripts.append([response(reviews=[{**VOTE, **changes}])])
        for script in scripts:
            client = FakeClient(script)
            with (
                self.subTest(script=script),
                self.assertRaises(planning.Error) as error,
            ):
                full.review(client, "critic", index, plans, {})
            self.assertNotIn("SECRET", str(error.exception))
            self.assertLessEqual(len(client.chat.completions.calls), full.MAX_ATTEMPTS)
        self.assertEqual(before, (self.work / planning.FILE).read_bytes())

    def test_character_review_pins_glossary_too(self):
        index, plans = self.prepare("character", proposal())
        self.assertEqual(index.stamp, full.Index(self.work, "character").stamp)

        def change(*_args, **_kwargs):
            self.global_file.write_text(json.dumps({"fixed_terms": {"九爷": "Nine"}}))
            return response(reviews=[VOTE])

        with (
            patch.object(llm, "call_chat", side_effect=change),
            self.assertRaises(storage.Conflict),
        ):
            full.review(object(), "critic", index, plans, {})

    def test_one_format_repair_keeps_lookups_and_does_not_echo_bad_answer(self):
        index, plans = self.prepare("character", proposal())
        for wrong in (
            response(reviews=[{**VOTE, "evidence": [120], "reason": "SECRET"}]),
            FakeResponse('{"reviews":SECRET'),
        ):
            client = FakeClient(
                [
                    lookup("read_passage", chapter=120, paragraph=1),
                    wrong,
                    response(reviews=[VOTE]),
                ]
            )
            (vote,) = full.review(client, "critic", index, plans, {})
            self.assertEqual(vote["decision"], "approve")
            calls = client.chat.completions.calls
            self.assertEqual(len(calls), 3)
            self.assertIn("上次回复", calls[-1]["messages"][0]["content"])
            self.assertIn(REVEAL, calls[-1]["messages"][-1]["content"])
            self.assertNotIn("SECRET", str(calls))
            self.assertNotIn("tools", calls[-1])

    def test_hard_cap_and_no_repair_of_network_errors_or_refusals(self):
        index, plans = self.prepare("character", proposal())
        blocked = response(reviews=[VOTE])
        blocked.choices[0].finish_reason = "content_filter"
        refused = response(reviews=[VOTE])
        refused.choices[0].message.refusal = "SECRET"
        capped = [
            FakeHTTPError("tools unsupported", 400),
            FakeHTTPError("response_format unsupported", 400),
            *[response(queries=[{"name": "get_context", "arguments": {"id": "120:1"}}])]
            * story_tools.MAX_ROUNDS,
            response(reviews=[]),
        ]
        self.assertEqual(len(capped), full.MAX_ATTEMPTS)
        for failed in (
            [FakeHTTPError("SECRET", 401)],
            [blocked],
            [refused],
            [response(), response()],
            capped,
        ):
            client = FakeClient([*failed, response(reviews=[VOTE])])
            with self.subTest(failed=failed), self.assertRaises(planning.Error):
                full.review(client, "critic", index, plans, {})
            self.assertEqual(len(client.chat.completions.calls), len(failed))
