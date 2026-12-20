"""Translation destinations, including the panel's optional follow-up stages."""

import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from novelkit import config, llm, observer, storage
from scripts import translate
from webpanel import server

credentials = server.creds_service
jobs = server.jobs_service


class TranslationModels(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "月光"
        self.work.mkdir()
        (self.work / "1_origin.txt").write_text("月色如水。", encoding="utf-8")
        for change in (
            patch.dict(
                os.environ,
                API_KEY="active-key",
                API_MODEL="active-model",
                API_PROTOCOL="openai_chat",
                API_BASE_URL="http://127.0.0.1:1/v1",
                NOVELKIT_WORKSPACE=str(self.root),
            ),
            patch.object(config, "_ENV_LOADED", True),
            patch.object(credentials, "ENV_PATH", self.root / ".env"),
            patch.object(jobs, "_JOB_DIR", self.root / "logs"),
            patch.object(jobs, "_JOBS", {}),
            patch.object(jobs, "_ORDER", []),
        ):
            change.start()
            self.addCleanup(change.stop)

    def save(self, **fields):
        result = credentials.save(
            {
                "action": "save_profile",
                "name": fields.get("protocol", "备用"),
                "version": credentials.status()["version"],
                "model": "other",
                "models": ["chosen", "image-in", "image-out"],
                **fields,
            }
        )
        self.assertTrue(result["ok"], result)
        status = result["status"]
        return {
            "profile_id": status["profiles"][-1]["id"],
            "profile_version": status["version"],
            "model": "chosen",
        }

    def request(self, action, **fields):
        match = re.fullmatch(r"(?P<work>.+)", self.work.name)
        with patch.object(server, "_json_response") as response:
            action(None, match, {"chapter": 1, **fields}, {})
            return response.call_args.args[1]

    def test_default_is_bound_to_active_model_and_legacy_requests_still_work(self):
        with patch.object(jobs, "start", return_value={"ok": True}) as start:
            self.request(server.api_translate)
            self.assertIsNone(start.call_args.kwargs["private_input"])
            self.request(server.api_translate, model="manual")
            self.assertIn("manual", start.call_args.args[1])
            self.assertIsNone(start.call_args.kwargs["private_input"])

            version = credentials.status()["version"]
            self.request(server.api_translate, profile_version=version)
            packet = json.loads(start.call_args.kwargs["private_input"])
            self.assertEqual(packet["selection"]["model"], "active-model")
            self.assertEqual(packet["client"]["api_key"], "active-key")
            os.environ["API_MODEL"] = ""
            with self.assertRaises(storage.Conflict):
                self.request(server.api_translate, profile_version=version)
            self.request(
                server.api_translate, profile_version=credentials.status()["version"]
            )
            packet = json.loads(start.call_args.kwargs["private_input"])
            self.assertEqual(packet["selection"]["model"], config.DEFAULT_MODEL)

    def test_feedback_is_validated_and_sent_only_on_the_private_pipe(self):
        (self.work / "1_translated.txt").write_text("Moonlight.", encoding="utf-8")
        for action, fields in (
            (server.api_translate, {"force": True}),
            (server.api_retranslate, {"rows": [1]}),
            (server.api_refine, {}),
        ):
            with (
                self.subTest(action=action.__name__),
                patch.object(jobs, "start", return_value={"ok": True}) as start,
            ):
                for invalid in (
                    None,
                    False,
                    [],
                    {},
                    42,
                    "长" * 2001,
                    "x\x00",
                    "\x0b",
                    "\x7f",
                    "\ud800",
                ):
                    with (
                        self.subTest(value=repr(invalid)[:20]),
                        self.assertRaises(server.RequestError),
                    ):
                        self.request(action, feedback=invalid, **fields)
                start.assert_not_called()
                self.request(action, feedback=" \t\r\n", **fields)
                self.assertIsNone(start.call_args.kwargs["private_input"])
                self.assertNotIn("--feedback-stdin", start.call_args.args[1])
                note = "长" * 2000
                self.request(action, feedback=f" {note} ", model="manual", **fields)
                argv = start.call_args.args[1]
                self.assertIn("--feedback-stdin", argv)
                self.assertNotIn("--profile-stdin", argv)
                self.assertIn("manual", argv)
                self.assertNotIn(note, str(argv))
                self.assertEqual(
                    json.loads(start.call_args.kwargs["private_input"]),
                    {"feedback": note},
                )

    def test_whole_chapter_feedback_reaches_each_batch_without_a_profile(self):
        from test_novelkit import FakeClient, FakeResponse
        from scripts import refine

        (self.work / "1_origin.txt").write_text(
            "月色如水。\n\n微风拂过。", encoding="utf-8"
        )
        (self.work / "1_translated.txt").write_text(
            "Moonlight.\n\nA breeze.", encoding="utf-8"
        )
        client = FakeClient(
            [
                FakeResponse(json.dumps({"revisions": [{"row": i, "text": text}]}))
                for i, text in enumerate(
                    ("The moonlight shimmered.", "A breeze stirred."), start=1
                )
            ]
        )
        with patch.object(jobs, "start", return_value={"ok": True}) as start:
            self.request(
                server.api_refine,
                feedback="  缩短句子\r\n保留 <画面>  ",
                model="chosen",
            )
        with (
            patch.object(refine, "MAX_SEGMENTS", 1),
            patch.object(llm, "create_client", return_value=client),
            patch.object(sys, "stdin") as stream,
        ):
            stream.buffer = io.BytesIO(start.call_args.kwargs["private_input"])
            self.assertEqual(refine.main(start.call_args.args[1][2:]), 0)
        self.assertEqual(len(client.chat.completions.calls), 2)
        for call in client.chat.completions.calls:
            self.assertEqual(call["model"], "chosen")
            system, user = call["messages"]
            self.assertNotIn("缩短句子", system["content"])
            self.assertIn("现译:", user["content"])
            self.assertIn(
                "【本次精修意见】\n缩短句子\n保留 &lt;画面&gt;", user["content"]
            )

    @unittest.skipUnless(importlib.util.find_spec("openai"), "requires OpenAI client")
    def test_selected_feedback_is_private_and_expires_after_the_job(self):
        from test_local_api import Handler, error_body, start_server

        (self.work / "1_origin.txt").write_text(
            "月色如水。\n\n微风拂过。", encoding="utf-8"
        )
        draft = self.work / "1_translated.txt"
        draft.write_text("Moonlight.\n\nA breeze.", encoding="utf-8")
        mock, state, url = start_server(
            "ok",
            reply=json.dumps(
                {
                    "terms": [],
                    "revisions": [{"row": 2, "text": "A breeze stirred."}],
                }
            ),
        )
        self.addCleanup(mock.server_close)
        self.addCleanup(mock.shutdown)
        choice = self.save(api_key="private-key", base_url=url)
        note = "临时意见-7c20b"
        snippets = server.snippets_service
        permanent = self.root / "prompt_snippets.json"
        with (
            patch.object(snippets, "SNIPPETS_PATH", permanent),
            patch.object(snippets, "_PROJECT_ROOT", self.root),
        ):
            snippets.save(self.work.name, "refine", "改动尽量小")
            before = permanent.read_bytes()
            self.wait(
                self.request(
                    server.api_refine,
                    rows=[2],
                    ignore_draft=True,
                    rag=True,
                    feedback=note,
                    **choice,
                )
            )
            self.assertEqual(len(state.bodies), 2)
            self.assertNotIn(note, str(state.bodies[0]))
            self.assertEqual(state.bodies[-1]["model"], "chosen")
            message = state.bodies[-1]["messages"][-1]["content"]
            self.assertIn("改动尽量小", message)
            self.assertIn(note, message)
            self.assertNotIn("现译:", message)
            self.assertNotIn("A breeze.", message)
            self.assertEqual(
                draft.read_text(encoding="utf-8"), "Moonlight.\n\nA breeze stirred."
            )
            self.wait(self.request(server.api_refine, rows=[2], **choice))
            self.assertNotIn(note, str(state.bodies[-1]))
            self.assertIn("改动尽量小", str(state.bodies[-1]))
            self.assertEqual(permanent.read_bytes(), before)

            def reject(handler):
                handler.rfile.read(int(handler.headers["Content-Length"]))
                handler._send(401, error_body(f"Rejected note {note}"))

            with patch.object(Handler, "do_POST", reject):
                for action, fields in (
                    (server.api_translate, {"force": True}),
                    (server.api_retranslate, {"rows": [2]}),
                    (server.api_refine, {"rows": [2]}),
                ):
                    with self.subTest(action=action.__name__):
                        self.wait(
                            self.request(action, feedback=note, **fields, **choice),
                            expected="failed",
                        )
                        self.assertIn("401", jobs.latest()["log"])
            self.assertNotIn(note, str(jobs._JOBS))
            for path in self.root.rglob("*"):
                if path.is_file():
                    self.assertNotIn(note.encode(), path.read_bytes(), str(path))

    @unittest.skipUnless(importlib.util.find_spec("openai"), "requires OpenAI client")
    def test_translation_feedback_follows_review_and_revision_but_not_other_tasks(self):
        from test_local_api import start_server

        mock, state, url = start_server(
            "ok",
            reply=json.dumps(
                {
                    "terms": [],
                    "translated_content": ["Moonlight."],
                    "decision": "revise",
                    "rows": [1],
                    "feedback": "补回比喻",
                    "translations": [
                        {"row": 1, "text": "Moonlight flowed like water."}
                    ],
                    "facts": [],
                }
            ),
        )
        self.addCleanup(mock.server_close)
        self.addCleanup(mock.shutdown)
        os.environ["API_BASE_URL"] = url
        choice = self.save(api_key="private-key", base_url=url)
        snippets = server.snippets_service
        permanent = self.root / "prompt_snippets.json"
        with (
            patch.object(snippets, "SNIPPETS_PATH", permanent),
            patch.object(snippets, "_PROJECT_ROOT", self.root),
        ):
            snippets.save(self.work.name, "translate", "整章常用要求")
            snippets.save(self.work.name, "retranslate", "选段常用要求")
            before = permanent.read_bytes()
            self.wait(
                self.request(
                    server.api_translate,
                    profile_version=choice["profile_version"],
                    feedback="  强调月光\r\n保留 <比喻>  ",
                    rag=True,
                    auto_refine=True,
                    observe=True,
                )
            )
            self.assertEqual(len(state.bodies), 5)
            rag, draft, review, revision, observe = state.bodies
            self.assertNotIn("强调月光", str([rag, observe]))
            for body in (draft, review, revision):
                self.assertEqual(body["model"], "active-model")
                system, user = body["messages"]
                self.assertNotIn("强调月光", system["content"])
                self.assertEqual(user["content"].count("强调月光"), 1)
                self.assertIn("整章常用要求", user["content"])
            for body in (draft, revision):
                self.assertIn(
                    "【本次翻译意见】\n强调月光\n保留 &lt;比喻&gt;",
                    body["messages"][-1]["content"],
                )
            self.assertIn("补回比喻", revision["messages"][-1]["content"])

            self.wait(
                self.request(
                    server.api_retranslate,
                    rows=[1],
                    rag=True,
                    feedback="突出水流 <意象>",
                    **choice,
                )
            )
            self.assertEqual(len(state.bodies), 7)
            self.assertNotIn("突出水流", str(state.bodies[-2]))
            self.assertEqual(state.bodies[-1]["model"], "chosen")
            system, user = state.bodies[-1]["messages"]
            self.assertNotIn("突出水流", system["content"])
            self.assertEqual(user["content"].count("突出水流"), 1)
            self.assertIn("【本次重译意见】\n突出水流 &lt;意象&gt;", user["content"])
            self.assertIn("选段常用要求", user["content"])
            self.assertNotIn("整章常用要求", user["content"])

            self.wait(self.request(server.api_retranslate, rows=[1], **choice))
            self.wait(self.request(server.api_translate, force=True, **choice))
            self.assertIn("选段常用要求", str(state.bodies[-2]))
            self.assertIn("整章常用要求", str(state.bodies[-1]))
            self.assertNotIn("强调月光", str(state.bodies[5:]))
            self.assertNotIn("突出水流", str(state.bodies[7:]))
            self.assertEqual(permanent.read_bytes(), before)

    def test_invalid_or_stale_never_falls_back(self):
        choice = self.save(
            api_key="private-key",
            capabilities={
                "image-in": {"text_input": False},
                "image-out": {"text_output": False},
            },
        )
        with patch.object(jobs, "start") as start:
            for action in (
                server.api_translate,
                server.api_refine,
                server.api_retranslate,
            ):
                for change in (
                    {"model": "missing"},
                    {"model": "image-in"},
                    {"model": "image-out"},
                    {"profile_id": "missing"},
                    {"profile_id": ""},
                    {"model": ""},
                ):
                    with (
                        self.subTest(action=action, change=change),
                        self.assertRaises(server.RequestError),
                    ):
                        self.request(action, rows=[1], **{**choice, **change})
                for version in (None, "outdated"):
                    with self.assertRaises(storage.Conflict):
                        self.request(
                            action, rows=[1], **{**choice, "profile_version": version}
                        )
                with self.assertRaises(server.RequestError):
                    self.request(
                        action,
                        rows=[1],
                        profile_version=choice["profile_version"],
                        model="chosen",
                    )
            start.assert_not_called()

    def test_subscription_has_no_http_key_or_address(self):
        for protocol in ("codex", "agy"):
            choice = self.save(protocol=protocol)
            with patch.object(jobs, "start", return_value={"ok": True}) as start:
                self.request(
                    server.api_translate, observe=True, feedback="请保留比喻", **choice
                )
            kwargs = start.call_args.kwargs
            self.assertIn("--profile-stdin", kwargs["after_success"])
            self.assertNotIn("--feedback-stdin", kwargs["after_success"])
            profile = {"selection": choice, "client": {"protocol": protocol}}
            self.assertEqual(json.loads(kwargs["follow_input"]), profile)
            self.assertEqual(
                json.loads(kwargs["private_input"]),
                {**profile, "feedback": "请保留比喻"},
            )
            args = translate.build_parser().parse_args(
                ["--dir", self.work.name, "--profile-stdin"]
            )
            with patch.object(sys, "stdin") as stream:
                stream.buffer = io.BytesIO(kwargs["private_input"])
                opts = llm.translation_options(args)
            self.assertEqual(opts, {"protocol": protocol, "timeout": args.timeout})
            self.assertEqual(args.model, "chosen")

    def test_incomplete_worker_packet_never_uses_environment_credentials(self):
        args = translate.build_parser().parse_args(
            ["--dir", self.work.name, "--profile-stdin"]
        )
        with patch.object(sys, "stdin") as stream:
            stream.buffer = io.BytesIO(
                json.dumps(
                    {
                        "selection": {"model": "chosen"},
                        "client": {
                            "protocol": "openai_chat",
                            "base_url": "http://127.0.0.1:2",
                        },
                    }
                ).encode()
            )
            with self.assertRaises(ValueError):
                llm.translation_options(args)

    def wait(self, result, expected="done"):
        self.assertTrue(result["ok"], result)
        ident = result["job"]["id"]
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            job = jobs.get(ident)
            if job["state"] != "running":
                self.assertEqual(job["state"], expected, job)
                return
            time.sleep(0.03)
        jobs.cancel(ident)
        self.fail("任务未结束")

    @unittest.skipUnless(importlib.util.find_spec("openai"), "requires OpenAI client")
    def test_rejected_provider_key_is_not_echoed_to_the_log(self):
        from test_local_api import Handler, error_body, start_server

        mock, _, url = start_server("ok")
        self.addCleanup(mock.server_close)
        self.addCleanup(mock.shutdown)
        choice = self.save(api_key="private-key", base_url=url)

        def reject(handler):
            handler.rfile.read(int(handler.headers["Content-Length"]))
            handler._send(
                401, error_body(f"Rejected {handler.headers['Authorization']}")
            )

        with patch.object(Handler, "do_POST", reject):
            self.wait(self.request(server.api_translate, **choice), expected="failed")
        log = next(jobs._JOB_DIR.glob("*.log")).read_text(encoding="utf-8")
        self.assertNotIn("private-key", log)
        self.assertIn("401", log)

    @unittest.skipUnless(importlib.util.find_spec("openai"), "requires OpenAI client")
    def test_all_translation_requests_use_selected_service_including_rag_review_and_observer(
        self,
    ):
        from test_local_api import Handler, start_server

        mock, state, url = start_server(
            "ok",
            reply=json.dumps(
                {
                    "terms": [],
                    "translated_content": ["The moonlight shimmered."],
                    "decision": "keep",
                    "facts": [],
                    "translations": [{"row": 1, "text": "Moonlight glistened."}],
                    "revisions": [{"row": 1, "text": "The moonlight glistened."}],
                }
            ),
        )
        self.addCleanup(mock.server_close)
        self.addCleanup(mock.shutdown)
        choice = self.save(api_key="private-key", base_url=url)
        before = credentials.status()
        authorized = []
        original = Handler.do_POST

        def receive(handler):
            authorized.append(
                handler.headers.get("Authorization") == "Bearer private-key"
            )
            original(handler)

        with patch.object(Handler, "do_POST", receive):
            self.wait(
                self.request(
                    server.api_translate,
                    observe=True,
                    auto_refine=True,
                    rag=True,
                    **choice,
                )
            )
            self.assertTrue((self.work / observer.PROGRESS).exists())
            self.assertEqual(len(state.bodies), 4)
            self.wait(
                self.request(server.api_retranslate, rows=[1], rag=True, **choice)
            )
            self.wait(self.request(server.api_refine, rows=[1], rag=True, **choice))
        self.assertEqual(authorized, [True] * 8)
        self.assertEqual([body["model"] for body in state.bodies], ["chosen"] * 8)
        self.assertEqual(credentials.status(), before)
        self.assertEqual(config.get_api_key(), "active-key")
        self.assertNotIn("private-key", str(jobs._JOBS))
        for root in (self.work, jobs._JOB_DIR):
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotIn(b"private-key", path.read_bytes(), str(path))


if __name__ == "__main__":
    unittest.main()
