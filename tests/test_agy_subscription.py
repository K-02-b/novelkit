"""Text, catalog and quota checks using a disposable executable or mock output."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from novelkit import agy_subscription as agy
from novelkit import config, llm, story, story_tools, subscriptions

_USAGE = {
    "status": "SUCCESS",
    "command": {
        "data": {
            "groups": [
                {
                    "buckets": [
                        {"id": "gemini-5h", "remaining_fraction": 0.8},
                        {"id": "gemini-weekly", "remaining_fraction": 0.4},
                    ]
                }
            ]
        }
    },
}
_DATA = {"event": "result", "result": {"status": "SUCCESS", "response": "答复"}}
_CLAUDE = "claude-opus-5-5-high"


def split_usage(weekly=1, short=1):
    groups = [
        {"name": "Gemini Models", "buckets": [
            {"id": "gemini-weekly", "remaining_fraction": 0},
            {"id": "gemini-5h", "remaining_fraction": 1, "disabled": True},
        ]},
        {"name": "Claude and GPT models", "buckets": [
            {"id": "3p-weekly", "remaining_fraction": weekly},
            {"id": "3p-5h", "remaining_fraction": short},
        ]},
    ]
    return {"status": "SUCCESS", "command": {"data": {"groups": groups}}}


class AgYCalls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.exe = self.home / ("agy.exe" if os.name == "nt" else "agy")
        self.exe.touch(mode=0o700)
        env = {
            "NOVELKIT_AGY_PATH": str(self.exe),
            "HOME": temp.name,
            "USERPROFILE": temp.name,
            "API_PROTOCOL": "agy",
            "API_MODEL": "",
            "API_BASE_URL": "https://other.invalid",
            "API_KEY": "other-provider-secret",
            "GEMINI_API_KEY": "do-not-forward",
            "PANEL_TOKEN": "never-forward",
            "OPENAI_API_KEY": "never-forward",
        }
        for context in (
            patch.dict(os.environ, env),
            patch.object(config, "_ENV_LOADED", True),
        ):
            context.start()
            self.addCleanup(context.stop)

    def test_sync_async_use_login_without_http_or_api_keys(self):
        seen = []

        def fake(command, **opts):
            self.assertEqual(command[0], str(self.exe))
            settings = json.loads(command[2])
            self.assertFalse(settings["useG1Credits"])
            self.assertIn("mcp(*)", settings["permissions"]["deny"])
            self.assertIn("command(*)", settings["permissions"]["deny"])
            self.assertIn("read_file(*)", settings["permissions"]["deny"])
            self.assertFalse(
                set(opts["env"])
                & {
                    "API_KEY",
                    "OPENAI_API_KEY",
                    "PANEL_TOKEN",
                    "API_BASE_URL",
                    "GEMINI_API_KEY",
                }
            )
            self.assertNotIn("章节一", str(command))
            if "usage" in command:
                opts["stdout"].write(json.dumps(_USAGE).encode())
            elif "--model" in command:
                seen.append(json.loads(opts["input"])["message"]["content"])
                self.assertEqual(command[command.index("--model") + 1], "gemini-test")
                self.assertIn("--disable-slash-commands", command)
                opts["stdout"].write(json.dumps(_DATA).encode())
            return subprocess.CompletedProcess(command, 0)

        async def back():
            client = llm.create_async_client()
            answer = await client.chat.completions.create(
                model="gemini-test", messages=[{"role": "user", "content": "章节一"}]
            )
            await client.close()
            return answer

        with (
            patch.object(config, "get_api_key", side_effect=AssertionError),
            patch.object(subprocess, "run", side_effect=fake),
        ):
            self.assertTrue(config.model_configured())
            self.assertEqual(config.get_base_url(), "")
            self.assertEqual(config.get_model(), config.default_model("agy"))
            client = llm.create_client()
            response = llm.call_chat(
                client,
                model="gemini-test",
                messages=[
                    {"role": "system", "content": "系统提示"},
                    {"role": "user", "content": "章节一"},
                ],
                response_format={"type": "json_object"},
            )
            self.assertEqual(llm.checked_message(response).content, "答复")
            self.assertEqual(llm.checked_message(asyncio.run(back())).content, "答复")
        self.assertIn("系统提示", seen[0])
        self.assertIn("JSON", seen[0])
        self.assertEqual(sum("章节一" in s for s in seen), 2)

    def test_story_review_queries_are_text_and_results_are_fed_back(self):
        text = "【玩家id——沈心】"
        (self.home / "1_origin.txt").write_text(
            text + "\n【等级：39】", encoding="utf-8"
        )
        row = {
            "id": "a" * 32,
            "kind": "identity",
            "chapter": 1,
            "paragraph": 1,
            "quote": text,
            "digest": story._digest(text),
        }
        index = story_tools.Index(self.home, 1)
        session = story_tools.Session(index, evidence={row["id"]: row})
        query = {"name": "get_context", "arguments": {"id": row["id"]}}
        replies = [
            {"response": json.dumps({"queries": [query]})},
            {"response": '{"decisions":[]}'},
        ]
        with patch.object(agy, "run_prompt", side_effect=replies) as run:
            result = story_tools.invoke(
                llm.create_client(protocol="agy"),
                "gemini-test",
                "审核",
                text,
                work=self.home,
                chapter=1,
                usage={},
                session=session,
            )
        self.assertEqual(result, {"decisions": []})
        first, second = (call.kwargs["prompt"] for call in run.call_args_list)
        header = first.splitlines()[0]
        self.assertIn("queries", header)
        self.assertNotIn("只返回最终答案", header)
        self.assertIn("禁止使用工具", header)
        self.assertNotIn("等级：39", first)
        self.assertIn("等级：39", second)

    def test_incomplete_invalid_or_depleted_quotas_block_prompts(self):
        for value in (True, 0, -1, "0.5", 1.05, None):
            usage = json.loads(json.dumps(_USAGE))
            usage["command"]["data"]["groups"][0]["buckets"][0][
                "remaining_fraction"
            ] = value
            with (
                self.subTest(value=value),
                patch.object(
                    agy, "_command", side_effect=["", json.dumps(usage)]
                ) as command,
            ):
                with self.assertRaisesRegex(subscriptions.Error, "额度"):
                    agy.complete(model="gemini-test", prompt="secret", timeout=1)
                self.assertEqual(command.call_count, 2)
        with patch.object(agy, "_command", side_effect=["", "{}"]):
            self.assertRaises(subscriptions.Error, agy.catalog, model=_CLAUDE)

    def test_split_limits_checked_for_every_prompt_and_verification(self):
        usage = json.dumps(split_usage())
        for model in (_CLAUDE, "gpt-5.4"):
            with patch.object(agy, "_command", side_effect=[
                "", usage, json.dumps(_DATA), "", json.dumps(split_usage(short=0)),
            ]) as command:
                self.assertEqual(agy.complete(model=model, prompt="提名", timeout=1), "答复")
                self.assertEqual(command.call_args.args[2], model)
                with self.assertRaisesRegex(subscriptions.Error, "Claude/GPT.*用完"):
                    agy.complete(model=model, prompt="翻译", timeout=1)
                self.assertEqual(command.call_count, 5)
        with patch.object(agy, "_command", side_effect=["", usage, _CLAUDE]):
            self.assertEqual(subscriptions.catalog("agy", model=_CLAUDE)[0]["id"], _CLAUDE)
        with patch.object(agy, "_command", side_effect=["", usage, "claude-other"]):
            with self.assertRaisesRegex(subscriptions.Error, "不在"):
                agy.catalog(model=_CLAUDE)
        with patch.object(agy, "_command", side_effect=["", usage]):
            with self.assertRaisesRegex(subscriptions.Error, "Gemini.*用完"):
                agy.catalog(model="gemini-test")

    def test_quota_groups_must_be_complete_and_unambiguous(self):
        split = split_usage()
        groups = split["command"]["data"]["groups"]
        groups.append({"buckets": [groups[1]["buckets"].pop()]})
        duplicate = split_usage()
        duplicate["command"]["data"]["groups"].append(duplicate["command"]["data"]["groups"][1])
        for usage in (_USAGE, split, duplicate, split_usage(weekly=0), split_usage(short=True)):
            with patch.object(agy, "_command", side_effect=["", json.dumps(usage)]) as command:
                with self.assertRaisesRegex(subscriptions.Error, "额度"):
                    agy.complete(model=_CLAUDE, prompt="翻译", timeout=1)
                self.assertEqual(command.call_count, 2)
        with patch.object(agy, "_command", return_value="") as command:
            with self.assertRaisesRegex(subscriptions.Error, "额度"):
                agy.complete(model="unknown-family", prompt="test", timeout=1)
            self.assertEqual(command.call_count, 1)

    def test_explicitly_disabled_short_window_still_requires_weekly_quota(self):
        usage = split_usage(weekly=0)
        buckets = usage["command"]["data"]["groups"][0]["buckets"]
        buckets[0]["remaining_fraction"] = 0.1
        with patch.object(agy, "_command", side_effect=["", json.dumps(usage), json.dumps(_DATA)]):
            self.assertEqual(agy.complete(model="gemini-test", prompt="test", timeout=1), "答复")
        buckets[0]["disabled"] = True
        with patch.object(agy, "_command", side_effect=["", json.dumps(usage)]):
            self.assertRaises(subscriptions.Error, agy.catalog, model="gemini-test")

    def test_provider_override_corrupt_settings_and_relative_executable(self):
        settings = self.home / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True)
        with patch.object(subprocess, "run") as run:
            for value in (
                '{"modelProvider":"gemini"}',
                '{"gcp":{"project":"test"}}',
                "{",
            ):
                settings.write_text(value, encoding="utf-8")
                self.assertRaises(subscriptions.Error, agy.catalog)
            settings.write_text("{}", encoding="utf-8")
            with patch.dict(os.environ, {"NOVELKIT_AGY_PATH": "./untrusted"}):
                self.assertRaises(subscriptions.Error, agy.catalog)
            self.assertRaises(
                subscriptions.Error,
                agy.complete,
                model="--settings",
                prompt="hello",
                timeout=10,
            )
            run.assert_not_called()

    def test_catalog_ignores_diagnostics_and_duplicates(self):
        with patch.object(
            agy,
            "_command",
            side_effect=[
                "",
                "Fetching available models...\n\x1b[92m✓ Gemini (gemini-4-hydrogen-low)\x1b[0m\ngemini-4-hydrogen-low\nclaude-test\n",
            ],
        ):
            rows = llm.create_client().models.list().data
        self.assertEqual([x.id for x in rows], ["gemini-4-hydrogen-low", "claude-test"])
        self.assertTrue(all(row.text_output for row in rows))
        self.assertRaises(subscriptions.Error, agy._models, "unrecognized output")

    def test_cli_failure_never_exposes_output_or_repeats(self):
        for response in (
            "bad-private-data",
            json.dumps(
                {"event": "result", "result": {"status": "ERROR", "error": "private"}}
            ),
            json.dumps(_DATA) + "\n" + json.dumps(_DATA),
        ):
            with patch.object(
                agy, "_command", side_effect=["", json.dumps(_USAGE), response]
            ) as command:
                with self.assertRaises(subscriptions.Error) as error:
                    llm.call_chat(
                        llm.create_client(),
                        model="gemini-test",
                        messages=[{"role": "user", "content": "private"}],
                    )
                self.assertNotIn("private", str(error.exception))
                self.assertEqual(command.call_count, 3)
        with (
            patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 1)
            ),
            self.assertRaisesRegex(subscriptions.Error, "超时"),
        ):
            agy.catalog()

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_rag_proposal_and_translation_each_check_claude_quota(self):
        self.exe.write_text(
            f"#!{sys.executable}\n"
            + f"usage = {json.dumps(split_usage())!r}\n"
            + r'''
import json, sys
from pathlib import Path
assert json.loads(sys.argv[2])["useG1Credits"] is False
command = sys.argv[3]
log = Path.home() / "calls"
with log.open("a") as calls:
    print(command, file=calls)
if command == "usage":
    print(usage)
elif command == "--model":
    assert sys.argv[4] == "claude-opus-5-5-high"
    assert "风" in json.loads(sys.stdin.readline())["message"]["content"]
    reply = {"terms": []} if log.read_text().count("--model") == 1 else {"translated_content": "The wind rose."}
    print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": json.dumps(reply)}}))
''',
            encoding="utf-8",
        )
        book = self.home / "book"
        book.mkdir()
        (book / "4_origin.txt").write_text("风起了。", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "scripts/translate.py", "--dir", str(book), "--chapter", "4",
             "--rag", "--rag-scope", "all", "--zh", "--retries", "0"],
            env={**os.environ, "API_MODEL": _CLAUDE},
            cwd=Path(__file__).resolve().parents[1], timeout=20, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.home / "calls").read_text().splitlines(), ["login", "usage", "--model"] * 2)
        self.assertIn("The wind rose.", (book / "4_translated.txt").read_text(encoding="utf-8"))

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_translation_cli_uses_subscription_only(self):
        self.exe.write_text(
            f"#!{sys.executable}\n"
            + """
import json,os,sys
assert "API_KEY" not in os.environ
if "usage" in sys.argv:
    print("""
            + repr(json.dumps(_USAGE))
            + """)
elif "--model" in sys.argv:
    assert "风" in json.loads(sys.stdin.readline())["message"]["content"]
    print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":json.dumps({"translated_content":"The wind rose."})}}))
""",
            encoding="utf-8",
        )
        book = self.home / "book"
        book.mkdir()
        (book / "1_origin.txt").write_text("风起了。", encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                "scripts/translate.py",
                "--dir",
                str(book),
                "--chapter",
                "1",
                "--zh",
                "--note",
                "--retries",
                "0",
            ],
            cwd=Path(__file__).resolve().parents[1],
            timeout=20,
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            result.returncode, 0, result.stdout.decode() + result.stderr.decode()
        )
        self.assertIn(
            "The wind rose.", (book / "1_translated.txt").read_text(encoding="utf-8")
        )
        self.assertNotIn(b"other-provider-secret", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
