"""Profile isolation, CLI compatibility and secret-free panel responses."""

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import config, storage
from webpanel.services import credentials, profiles


class ModelProfiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / ".env"
        for change in (
            patch.object(credentials, "ENV_PATH", self.path),
            patch.dict(os.environ),
            patch.object(config, "_ENV_LOADED", True),
        ):
            change.start()
            self.addCleanup(change.stop)
        for name in ("API_BASE_URL", "API_KEY", "API_MODEL", "API_PROTOCOL"):
            os.environ.pop(name, None)
        self.path.write_text(
            "# keep this\nOTHER=yes\nAPI_KEY=old-secret\nAPI_MODEL=old\nAPI_BASE_URL=https://old.test/v1\n",
            encoding="utf-8",
        )

    def change(self, action="save_profile", **fields):
        result = credentials.save(
            {"action": action, "version": credentials.status()["version"], **fields}
        )
        self.assertTrue(result["ok"], result.get("error"))
        self.assertNotIn("old-secret", json.dumps(result))
        self.assertNotIn("new-secret", json.dumps(result))
        return result["status"]

    def add(self, activate=True):
        return self.change(
            id="",
            name="第二组",
            base_url="https://new.test/v1",
            model="new",
            models=["plus", "new", "plus"],
            api_key="new-secret",
            activate=activate,
        )

    def test_legacy_migration_switch_reload_and_delete(self):
        self.assertEqual(credentials.status()["active_id"], "default")
        data = self.add()
        new = data["active_id"]
        self.assertEqual(data["profiles"][1]["models"], ["plus", "new"])
        self.assertEqual(config.get_api_key(), "new-secret")
        self.assertEqual(config.get_base_url(), "https://new.test/v1")
        self.assertEqual(config.get_model(), "new")
        for file in [self.path, self.path.with_name(".env.bak")]:
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.change("activate_profile", id="default")
        self.assertEqual(config.get_api_key(), "old-secret")
        self.assertEqual(config.get_base_url(), "https://old.test/v1")
        self.assertEqual(config.get_model(), "old")
        self.change("activate_profile", id=new, model="plus")
        for name in ("API_BASE_URL", "API_KEY", "API_MODEL", "API_PROTOCOL"):
            os.environ.pop(name)
        config.load_env(self.path)
        self.assertEqual(config.get_api_key(), "new-secret")
        self.assertEqual(config.get_model(), "plus")
        self.assertEqual(config._parse_env_file(self.path)["API_MODEL"], "plus")
        self.assertNotIn("old-secret", str(config._parse_env_file(self.path)))
        self.assertEqual(credentials.status()["active_id"], new)
        self.change("delete_profile", id="default")
        contents = self.path.read_text(encoding="utf-8")
        self.assertTrue(contents.startswith("# keep this\nOTHER=yes\n"))
        self.assertNotIn("old-secret", contents)
        self.assertEqual(contents.count(profiles.PREFIX), 1)

    def test_blank_secret_is_scoped_and_editing_inactive_preserves_live_credentials(
        self,
    ):
        data = self.add(activate=False)
        self.assertEqual(data["active_id"], "default")
        key = data["profiles"][1]["id"]
        self.change(id=key, name="备用", model="manual", models=[], api_key="")
        self.assertEqual(config.get_api_key(), "old-secret")
        self.change("activate_profile", id=key)
        self.assertEqual(config.get_api_key(), "new-secret")
        self.assertEqual(config.get_model(), "manual")
        self.change(
            id=key, name="备用", base_url="https://other.test", api_key="rotated"
        )
        self.assertEqual(config.get_api_key(), "rotated")

    def test_invalid_or_stale_mutations_do_not_replace_a_live_profile(self):
        version = credentials.status()["version"]
        state = self.add()
        saved = self.path.read_bytes()
        with self.assertRaises(storage.Conflict):
            credentials.save(
                {"version": version, "action": "activate_profile", "id": "default"}
            )
        base = {
            "version": state["version"],
            "action": "save_profile",
            "id": state["active_id"],
            "name": "组",
        }
        for update in (
            {"id": "", "api_key": ""},
            {"base_url": "https://changed.test"},
            {"base_url": "https://user:other@new.test", "api_key": "new-secret"},
            {"api_key": "new-secret\nAPI_KEY=changed"},
            {"model": "bad\rvalue"},
            {"models": ["x"] * 2 + [3]},
            {"models": [str(i) for i in range(501)]},
            {"name": "默认配置"},
            {"action": "delete_profile"},
            {"action": "activate_profile", "model": "other"},
        ):
            result = credentials.save({**base, **update})
            self.assertFalse(result["ok"])
            self.assertNotIn("secret", str(result))
            self.assertEqual(self.path.read_bytes(), saved)
        self.assertFalse(
            credentials.save({"API_BASE_URL": "https://unrelated.test"})["ok"]
        )
        self.assertEqual(self.path.read_bytes(), saved)

    def test_verify_uses_live_group_filters_provider_payloads(self):
        current = self.add()
        with patch("novelkit.llm.create_client") as create:
            client = create.return_value
            client.models.list.return_value = {
                "data": [
                    {"id": "a", "dump": "new-secret"},
                    {"id": "a"},
                    {"id": "new-secret"},
                    {"id": "invalid\nid"},
                    {"id": "b"},
                ]
            }
            result = credentials.verify_model_api(current["version"])
            self.assertEqual(result["models"], ["a", "b"])
            self.assertNotIn("new-secret", str(result))
            self.assertEqual(create.call_args.kwargs["api_key"], "new-secret")
            self.assertEqual(create.call_args.kwargs["base_url"], "https://new.test/v1")
            client.close.assert_called_once()
            self.change("activate_profile", id="default")
            with self.assertRaises(storage.Conflict):
                credentials.verify_model_api(current["version"])
            create.assert_called_once()

    def test_protocol_defaults_and_key_isolation(self):
        from novelkit import llm
        from unittest.mock import MagicMock

        for protocol, url in [
            ("anthropic_messages", "https://api.anthropic.com/v1"),
            ("dashscope", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            ("openai_responses", "https://api.openai.com/v1"),
        ]:
            with self.subTest(protocol=protocol), patch.dict(
                os.environ, API_PROTOCOL=protocol, API_BASE_URL="", API_KEY="fake"
            ):
                self.assertEqual(config.get_base_url(), url)
                for asynchronous in (False, True):
                    ctor = "_ProtocolAsyncClient" if asynchronous else "_ProtocolSyncClient"
                    factory = llm.create_async_client if asynchronous else llm.create_client
                    sdk = MagicMock()
                    with patch.object(llm, ctor) as adapter, patch.object(llm, "_import_openai", return_value=sdk):
                        factory()
                        if protocol == "dashscope":
                            call = sdk.AsyncOpenAI if asynchronous else sdk.OpenAI
                            self.assertEqual(call.call_args.kwargs["base_url"], url)
                        else:
                            self.assertEqual(adapter.call_args.args[2], url)
                with patch.object(llm, "create_client") as create:
                    create.return_value.models.list.return_value = {"data": []}
                    self.assertTrue(credentials.verify_model_api()["ok"])
                    self.assertEqual(create.call_args.kwargs["base_url"], url)
                    self.assertTrue(credentials.discover_models({"protocol": protocol})["ok"])
                    self.assertEqual(create.call_args.kwargs["base_url"], url)
                    self.assertFalse(credentials.discover_models({"protocol": "openai_chat"})["ok"])
                    self.assertEqual(create.call_count, 2)
                self.assertFalse(credentials.save({"API_PROTOCOL": "openai_chat"})["ok"])
                self.assertFalse(credentials.save({
                    "action": "save_profile", "id": "default", "name": "same",
                    "version": credentials.status()["version"], "protocol": "openai_chat",
                })["ok"])
                self.assertEqual(llm.resolve_base_url("", "openai_chat"), config.DEFAULT_BASE_URL)

    def test_damaged_groups_fail_closed(self):
        self.path.write_text(profiles.PREFIX + "{broken", encoding="utf-8")
        before = self.path.read_bytes()
        self.assertFalse(credentials.status()["ok"])
        self.assertFalse(
            credentials.save({"action": "save_profile", "name": "book"})["ok"]
        )
        self.assertEqual(self.path.read_bytes(), before)

    def test_protocols_normalization_adapters_and_discover_models(self):
        import httpx
        from novelkit import llm

        # 1) URL normalization across all 4 protocols
        self.assertEqual(
            llm.resolve_base_url("https://dashscope.aliyuncs.com/api/v1", "dashscope"),
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        )
        self.assertEqual(
            llm.resolve_base_url("https://dashscope.aliyuncs.com", "dashscope"),
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        )
        self.assertEqual(
            llm.endpoint_preview("https://api.openai.com/v1", "openai_responses")["chat_url"],
            "https://api.openai.com/v1/responses",
        )
        self.assertEqual(
            llm.endpoint_preview("https://api.anthropic.com", "anthropic_messages")["chat_url"],
            "https://api.anthropic.com/v1/messages",
        )

        # 2) Save & switch profile protocol cleanly in .env (API_PROTOCOL)
        saved = self.change(
            id="",
            name="百炼组",
            protocol="dashscope",
            base_url="https://dashscope.aliyuncs.com/api/v1",
            model="qwen-plus",
            models=["qwen-plus"],
            api_key="new-secret",
            activate=True,
        )
        ds_id = saved["active_id"]
        self.assertEqual(config.get_protocol(), "dashscope")
        self.assertEqual(saved["profiles"][1]["protocol"], "dashscope")
        self.change("activate_profile", id="default")
        self.assertEqual(config.get_protocol(), "openai_chat")
        self.change("activate_profile", id=ds_id)
        self.assertEqual(config.get_protocol(), "dashscope")

        # 3) Responses API & Anthropic Messages protocol adapters (chat + models)
        seen = []

        def mock_handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, str(request.url), dict(request.headers)))
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "m-1"}, {"id": "m-2"}]})
            if request.url.path.endswith("/responses"):
                body = json.loads(request.content.decode())
                self.assertEqual(body["instructions"], "Be brief.")
                return httpx.Response(
                    200,
                    json={
                        "output_text": '{"ok": true}',
                        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    },
                )
            if request.url.path.endswith("/messages"):
                body = json.loads(request.content.decode())
                self.assertEqual(body["system"], "Be brief.")
                self.assertEqual(request.headers.get("x-api-key"), "anth-key")
                self.assertEqual(request.headers.get("anthropic-version"), "2023-06-01")
                return httpx.Response(
                    200,
                    json={
                        "content": [
                            {"type": "thinking", "thinking": "step 1"},
                            {"type": "text", "text": "translated"},
                        ],
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 12, "output_tokens": 8},
                    },
                )
            return httpx.Response(404)

        resp_client = llm._ProtocolSyncClient(
            "openai_responses", "resp-key", "https://api.openai.com/v1", timeout=5.0
        )
        resp_client._http = httpx.Client(
            transport=httpx.MockTransport(mock_handler),
            headers={"Authorization": "Bearer resp-key"},
        )
        out_r = resp_client.chat.completions.create(
            model="gpt-5",
            messages=[
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "Hi"},
            ],
            response_format={"type": "json_object"},
        )
        self.assertEqual(out_r.choices[0].message.content, '{"ok": true}')
        self.assertEqual(out_r.usage.total_tokens, 15)
        self.assertEqual(profiles.discovered(resp_client.models.list(), "resp-key"), ["m-1", "m-2"])
        resp_client.close()

        anth_client = llm._ProtocolSyncClient(
            "anthropic_messages", "anth-key", "https://api.anthropic.com", timeout=5.0
        )
        anth_client._http = httpx.Client(
            transport=httpx.MockTransport(mock_handler),
            headers={"x-api-key": "anth-key", "anthropic-version": "2023-06-01"},
        )
        out_a = anth_client.chat.completions.create(
            model="claude-sonnet-4",
            messages=[
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "Hi"},
            ],
        )
        self.assertEqual(out_a.choices[0].message.content, "translated")
        self.assertEqual(out_a.choices[0].message.reasoning_content, "step 1")
        self.assertEqual(profiles.discovered(anth_client.models.list(), "anth-key"), ["m-1", "m-2"])
        anth_client.close()

        # 4) discover_models: unsaved key, saved key same-host reuse, host-change rejection, and 404 hint
        with patch("novelkit.llm.create_client") as create:
            create.return_value.models.list.return_value = {
                "data": [{"id": "qwen-max"}, {"id": "unsaved-secret"}]
            }
            res = credentials.discover_models(
                {
                    "protocol": "dashscope",
                    "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    "api_key": "unsaved-secret",
                }
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["models"], ["qwen-max"])
            self.assertNotIn("unsaved-secret", json.dumps(res))
            self.assertEqual(
                create.call_args.kwargs["base_url"],
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            )
            # Reusing saved key on a DIFFERENT host must be rejected
            rejected = credentials.discover_models(
                {
                    "id": ds_id,
                    "protocol": "openai_chat",
                    "base_url": "https://evil.example/v1",
                    "api_key": "",
                }
            )
            self.assertFalse(rejected["ok"])
            # 404 on /models returns friendly unsupported message without leaking key
            create.return_value.models.list.side_effect = llm.ProtocolHTTPError(404, "Not Found")
            not_supported = credentials.discover_models(
                {
                    "protocol": "openai_chat",
                    "base_url": "https://custom.example/v1",
                    "api_key": "unsaved-secret",
                }
            )
            self.assertFalse(not_supported["ok"])
            self.assertTrue(not_supported.get("unsupported"))
            self.assertNotIn("unsaved-secret", json.dumps(not_supported))


if __name__ == "__main__":
    unittest.main()
