"""Offline app-server protocol tests. Never launch the installed Codex CLI."""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novelkit import codex_subscription as codex
from novelkit import llm, story_tools
from novelkit.subscriptions import Error

MODEL = "gpt-5.4"
PROMPT = "private manuscript · 书稿"
PARAMS = {"model": MODEL, "prompt": PROMPT, "timeout": 5}

_SERVER = r"""
import base64, hashlib, json, os, sys, time
from pathlib import Path

mode = sys.argv[1]
home = Path.home()
assert not os.getenv("CODEX_HOME") or Path(os.environ["CODEX_HOME"]) == home / ".codex"
assert "API_KEY" not in os.environ and "OPENAI_API_KEY" not in os.environ
assert "OPENAI_BASE_URL" not in os.environ and "CODEX_API_KEY" not in os.environ
assert "private manuscript" not in str(sys.argv)
assert sys.argv[2:5] == ["app-server", "--listen", "stdio://"]
opts = dict(v.split("=", 1) for v in sys.argv[6::2])
assert opts["model_provider"] == '"openai"'
assert opts["openai_base_url"] == '"https://chatgpt.com/backend-api/codex"'
assert opts["web_search"] == '"disabled"'
assert opts["features.code_mode"] == opts["features.code_mode_host"] == "true"
assert all(opts["features." + key] == "false" for key in ("hooks", "shell_tool", "apps", "plugins"))
assert Path.cwd() != home
tid, turn = "fresh-thread", "turn1"
folder = home / ".codex" / "generated_images" / tid

def send(**message):
    print(json.dumps(message), flush=True)

def completed(item, thread=tid, current=turn):
    send(method="item/completed", params=dict(threadId=thread, turnId=current, item=item))

for line in sys.stdin:
    req = json.loads(line)
    with (home / "requests").open("a") as log:
        print(json.dumps(req), file=log)
    method = req.get("method")
    if method is None:
        break
    params = req["params"]
    def reply(**value):
        send(id=req["id"], result=value)
    if method == "initialize":
        if mode == "timeout":
            time.sleep(20)
        if mode == "oversize":
            print("x" * 50000, flush=True)
            break
        reply(codexHome=str(home))
    elif method == "initialized":
        continue
    elif method == "config/read":
        cfg = dict(model_provider="openai", mcp_servers={"local": {"enabled": True}})
        if mode == "redirect":
            cfg["openai_base_url"] = "https://gateway.invalid"
        cfg["features"] = dict(code_mode=True, code_mode_host=True)
        reply(config=cfg)
    elif method == "account/read":
        assert not params.get("refreshToken")
        account = {"type": "chatgpt", "email": "private@example.test", "planType": "free"}
        if mode == "key":
            account = {"type": "apiKey"}
        if mode == "logged_out":
            account = None
        reply(account=account, requiresOpenaiAuth=True)
    elif method == "account/rateLimits/read":
        if mode == "old":
            send(id=req["id"], error={"code": -32601, "message": "unavailable"})
        elif mode == "empty":
            reply(ordinaryUsageAllowed=False)
        elif mode == "week":
            reply(rateLimitsByLimitId={"codex": {"secondary": {"usedPercent": 100}}})
        else:
            reply(rateLimits={"primary": {"usedPercent": 101 if mode == "spent" else 20},
                              "credits": {"hasCredits": True}})
    elif method == "model/list":
        assert params["modelProvider"] == "openai"
        if params.get("cursor"):
            reply(data=[{"id": "text-only", "inputModalities": ["text"]}])
        else:
            reply(data=[{"id": "gpt-5.4", "inputModalities": ["image", "text", "audio"],
                         "contextLength": 128000, "maxOutputTokens": 8192, "max_input_tokens": 120000},
                        {"id": "gpt-5.4"}, {"id": "bad\nid"}, {"id": "internal", "hidden": True}],
                  nextCursor="next")
    elif method == "thread/start":
        assert params["model"] == "gpt-5.4" and params["modelProvider"] == "openai"
        assert params["sandbox"] == "read-only" and params["ephemeral"]
        assert params["approvalPolicy"] == "never"
        assert params["config"]["mcp_servers"]["local"]["enabled"] is False
        reply(thread={"id": tid, "ephemeral": True}, cwd=str(Path.cwd()),
              modelProvider="third-party" if mode == "provider" else "openai",
              model=params["model"], approvalPolicy="never",
              sandbox={"type": "readOnly", "networkAccess": mode == "network"})
    elif method == "turn/start":
        assert params["approvalPolicy"] == "never"
        assert params["sandboxPolicy"] == {"type": "readOnly", "networkAccess": False}
        assert params["threadId"] == tid
        if mode in ("cover", "profile"):
            assert params["input"][0]["type"] == "text" and params["input"][0]["text"].strip()
        else:
            assert params["input"][0] == {"type": "text", "text": "private manuscript · 书稿"}
        if mode == "failure":
            print("private diagnostics", file=sys.stderr)
            send(id=req["id"], error={"code": 500, "message": "private diagnostics"})
            break
        if mode == "approval":
            send(id=70, method="item/commandExecution/requestApproval", params={})
            continue
        if mode == "command":
            send(method="item/started", params={"item": {"type": "commandExecution"}})
        if mode == "switch":
            send(method="account/updated", params={"authMode": "apikey"})
        completed(dict(id="intro", type="agentMessage", phase="commentary", text="ignore"))
        reply(turn={"id": turn, "status": "inProgress"})
        completed(dict(id="other", type="imageGeneration", status="completed", result="invalid"), current="old")
        if opts["features.image_generation"] == "true":
            refs = []
            for entry in params["input"][1:]:
                assert entry["type"] == "localImage"
                path = Path(entry["path"])
                assert path.parent == Path.cwd()
                assert path.read_bytes() == (home / f"expected-{len(refs)}").read_bytes()
                refs.append(dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            raw = (home / "fixture.png").read_bytes()
            item = dict(type="imageGeneration", id="img", status="completed", inputImages=refs)
            if mode in ("saved", "outside", "stale", "symlink"):
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / "img.png"
                if mode == "outside":
                    target = home / "fixture.png"
                elif mode == "saved":
                    target.write_bytes(raw)
                elif mode == "symlink":
                    target.symlink_to(home / "fixture.png")
                item.update(fileId="fixture", savedPath=str(target))
            else:
                if mode == "corrupt":
                    raw = b"not an image"
                if mode == "reversed":
                    refs.reverse()
                item["result"] = base64.b64encode(raw).decode()
            if mode == "image_limit":
                item.update(status="failed", failure=dict(type="usageLimitExceeded", limitId="images"))
            if mode not in ("text_only", "disabled"):
                completed(item)
            if mode in ("exec", "disabled"):
                output = "private diagnostics: code-mode host is disabled" if mode == "disabled" else "ok"
                receipt = dict(type="functionCallOutput", id="img", name="exec", namespace=None,
                               output=[dict(type="input_text", text=output)])
                send(method="item/started", params=dict(threadId=tid, turnId=turn, item=receipt))
                completed(receipt)
            if mode == "duplicate":
                completed({**item, "id": "second"})
            completed(dict(type="agentMessage", id="text", text=str(home / "fixture.png")))
        else:
            completed(dict(id="result", type="agentMessage", phase="final_answer", text="答案"))
            completed(dict(id="bad", type="agentMessage", text="wrong"), thread="other")
        state = "failed" if mode == "interrupted" else "completed"
        send(method="turn/completed", params={"threadId": tid, "turn": {"id": turn, "status": state, "items": []}})
    else:
        raise AssertionError(method)
"""


def png(color):
    output = io.BytesIO()
    Image.new("RGB", (8, 12), color).save(output, "PNG")
    return output.getvalue()


class CodexSubscription(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        (self.home / ".codex").mkdir()
        self.script = self.home / "fixture.py"
        self.script.write_text(_SERVER, encoding="utf-8")
        self.output = png("navy")
        (self.home / "fixture.png").write_bytes(self.output)
        self.refs = [("image/png", png(c)) for c in ("gold", "orange", "green")]
        for i, (_, raw) in enumerate(self.refs):
            (self.home / f"expected-{i}").write_bytes(raw)
        env = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "CODEX_HOME": str(self.home / ".codex"),
            "API_KEY": "secret",
            "OPENAI_API_KEY": "secret",
            "CODEX_API_KEY": "secret",
            "OPENAI_BASE_URL": "https://gateway.invalid",
        }
        self.mode = "ok"
        argv = codex._argv

        def fake(images):
            return [sys.executable, str(self.script), self.mode, *argv(images)[1:]]

        for change in (
            patch.dict(os.environ, env),
            patch.object(codex, "executable", return_value=sys.executable),
            patch.object(codex, "_argv", fake),
        ):
            change.start()
            self.addCleanup(change.stop)

    def messages(self):
        return [
            json.loads(line)
            for line in (self.home / "requests").read_text().splitlines()
        ]

    def test_bad_home_explains_setup_before_launch(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.home / "missing")}):
            self.assertRaisesRegex(Error, "CODEX_HOME.*codex login", codex.catalog)
        with patch.dict(os.environ, {"CODEX_HOME": "relative"}):
            self.assertRaisesRegex(Error, "CODEX_HOME.*绝对路径", codex.catalog)
        self.assertFalse((self.home / "requests").exists())

    def test_profile_routes_sync_and_async_writing_without_api(self):
        self.mode = "profile"
        options = {"model": MODEL, "messages": [{"role": "user", "content": PROMPT}]}

        async def review():
            client = llm.create_async_client(protocol="codex", timeout=5)
            try:
                return await client.chat.completions.create(**options)
            finally:
                await client.close()

        with patch.object(llm.config, "get_api_key", side_effect=AssertionError):
            client = llm.create_client(protocol="codex", timeout=5)
            self.assertEqual(
                llm.checked_message(llm.call_chat(client, **options)).content, "答案"
            )
            self.assertEqual(llm.checked_message(asyncio.run(review())).content, "答案")
        turns = [req for req in self.messages() if req.get("method") == "turn/start"]
        self.assertEqual(len(turns), 2)
        for turn in turns:
            self.assertIn(PROMPT, turn["params"]["input"][0]["text"])

    def test_only_internal_lookup_turns_allow_queries_as_text(self):
        self.mode = "profile"
        client = llm.create_client(protocol="codex", timeout=5)
        guide = story_tools._JSON_GUIDE
        lookup = story_tools._messages("审核", "[]", PROMPT, [], False, False, guide)
        # Identical ordinary strings cannot opt a task into lookup mode.
        ordinary = json.loads(json.dumps(lookup))
        final = story_tools._messages("审核", "[]", guide, [], False, True, guide)
        for messages in (lookup, ordinary, final):
            llm.call_chat(client, model=MODEL, messages=messages)
        threads = [
            r["params"] for r in self.messages() if r.get("method") == "thread/start"
        ]
        turns = [
            r["params"] for r in self.messages() if r.get("method") == "turn/start"
        ]
        self.assertEqual((len(threads), len(turns)), (3, 3))
        for index, (thread, turn) in enumerate(zip(threads, turns)):
            instructions = thread["baseInstructions"]
            header = turn["input"][0]["text"].splitlines()[0]
            self.assertIn("Do not use tools", instructions)
            self.assertIn("禁止使用工具", header)
            self.assertEqual("queries" in instructions, index == 0)
            self.assertEqual("queries" in header, index == 0)
            self.assertEqual("只返回最终答案" in header, index != 0)

    def test_catalog_keeps_supported_modalities_only_and_paginates(self):
        self.assertEqual(
            codex.catalog(),
            [
                {
                    "id": MODEL,
                    "input_modalities": ["image", "text", "audio"],
                    "context_length": 128000,
                    "max_output_tokens": 8192,
                    "max_input_tokens": 120000,
                },
                {"id": "text-only", "input_modalities": ["text"]},
            ],
        )
        methods = [m["method"] for m in self.messages()]
        self.assertEqual(methods.count("model/list"), 2)
        self.assertNotIn("thread/start", methods)

    def test_rejects_non_subscription_and_unsafe_overrides_before_prompt(self):
        for mode in ("key", "logged_out", "redirect", "provider", "network"):
            with self.subTest(mode=mode), self.assertRaises(Error):
                self.mode = mode
                codex.complete(**PARAMS)
        self.assertNotIn("turn/start", [m["method"] for m in self.messages()])

    def test_both_windows_and_usage_denial_stop_before_thread(self):
        for mode in ("empty", "spent", "week"):
            with self.subTest(mode=mode), self.assertRaisesRegex(Error, "额度已用完"):
                self.mode = mode
                codex.generate(**PARAMS, references=[])
        self.assertNotIn("thread/start", [m["method"] for m in self.messages()])

    def test_only_matching_final_answer_and_older_cli_without_usage_method(self):
        for self.mode in ("ok", "old"):
            self.assertEqual(codex.complete(**PARAMS), "答案")
        self.mode = "interrupted"
        with self.assertRaises(Error):
            codex.complete(**PARAMS)

    def test_reference_order_verified_and_temporary_files_removed(self):
        self.assertEqual(codex.generate(**PARAMS, references=self.refs), self.output)
        turn = self.messages()[-1]["params"]
        self.assertEqual(len(turn["input"]), 4)
        self.assertFalse(Path(turn["input"][1]["path"]).parent.exists())
        self.mode = "reversed"
        with self.assertRaisesRegex(Error, "参考图"):
            codex.generate(**PARAMS, references=self.refs)

    def test_path_must_be_a_fresh_cli_output_for_this_thread(self):
        self.mode = "saved"
        self.assertEqual(codex.generate(**PARAMS, references=[]), self.output)
        self.mode = "stale"
        with self.assertRaises(Error):
            codex.generate(**PARAMS, references=[])

    def test_exec_receipt_does_not_replace_the_image(self):
        self.mode = "exec"
        self.assertEqual(codex.generate(**PARAMS, references=[]), self.output)

    def test_code_mode_and_image_limit_errors_are_specific_and_redacted(self):
        for mode, reason in (
            ("disabled", "code-mode host is disabled"),
            ("image_limit", "生图额度"),
        ):
            self.mode = mode
            with (
                self.subTest(mode=mode),
                self.assertRaisesRegex(Error, reason) as caught,
            ):
                codex.generate(**PARAMS, references=[])
            self.assertNotIn("private", str(caught.exception))

    def test_even_a_valid_png_outside_the_fresh_thread_is_rejected(self):
        self.mode = "outside"
        with self.assertRaises(Error):
            codex.generate(**PARAMS, references=[])

    @unittest.skipIf(os.name == "nt", "requires permission to create symlinks")
    def test_image_symlinks_rejected(self):
        self.mode = "symlink"
        with self.assertRaises(Error):
            codex.generate(**PARAMS, references=[])

    def test_no_artifacts_from_text_multiple_calls_invalid_or_failed_results(self):
        for mode in ("text_only", "duplicate", "corrupt", "interrupted", "failure"):
            self.mode = mode
            with self.subTest(mode=mode), self.assertRaises(Error) as caught:
                codex.generate(**PARAMS, references=[])
            self.assertNotIn("private", str(caught.exception))
            self.assertNotIn(str(self.home), str(caught.exception))

    def test_denies_server_approval_and_bounds_output(self):
        self.mode = "approval"
        with self.assertRaises(Error):
            codex.complete(**PARAMS)
        denied = self.messages()[-1]
        self.assertEqual(denied["id"], 70)
        self.assertIn("error", denied)
        self.mode = "oversize"
        with patch.object(codex, "_MAX_LINE", 4096), self.assertRaises(Error):
            codex.complete(**PARAMS)

    def test_unexpected_command_or_account_switch_rejects_the_answer(self):
        for mode in ("command", "switch"):
            self.mode = mode
            with self.subTest(mode=mode), self.assertRaises(Error):
                codex.complete(**PARAMS)

    def test_deadline_terminates_stalled_process(self):
        self.mode = "timeout"
        start = time.monotonic()
        with self.assertRaisesRegex(Error, "超时"):
            codex.complete(**{**PARAMS, "timeout": 0.3})
        self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()
