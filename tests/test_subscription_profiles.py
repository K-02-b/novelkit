"""Subscription profiles never borrow HTTP credentials or probe logins on load."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import config, llm, storage, subscriptions
from webpanel.services import credentials, profiles

FIELDS = ("API_KEY", "API_BASE_URL", "API_MODEL", "API_PROTOCOL")
DEFAULT = "gemini-4-hydrogen-low"


class SubscriptionProfiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / ".env"
        self.path.write_text(
            "OTHER=keep\nAPI_KEY=old-secret\nAPI_BASE_URL=https://old.test/v1\n"
            "API_PROTOCOL=openai_chat\nAPI_MODEL=old\n",
            encoding="utf-8",
        )
        for change in (
            patch.object(credentials, "ENV_PATH", self.path),
            patch.dict(os.environ),
            patch.object(config, "_ENV_LOADED", True),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.reload()
        catalog = patch.object(subscriptions, "catalog")
        self.catalog = catalog.start()
        self.addCleanup(catalog.stop)
        client = patch.object(llm, "create_client")
        self.client = client.start()
        self.addCleanup(client.stop)

    def tearDown(self):
        self.client.assert_not_called()

    def reload(self):
        for field in FIELDS:
            os.environ.pop(field, None)
        config.load_env(self.path)

    def save(self, action="save_profile", **fields):
        result = credentials.save(
            {"action": action, "version": credentials.status()["version"], **fields}
        )
        self.assertTrue(result["ok"], result.get("error"))
        self.assertNotIn("secret", str(result))
        return result["status"]

    def assert_subscription(self, model=DEFAULT):
        values = dict(zip(FIELDS, ("", "", model, "agy")))
        parsed = config._parse_env_file(self.path)
        for field, value in values.items():
            self.assertEqual(os.environ[field], value)
            self.assertEqual(parsed[field], value)
        self.assertEqual(parsed["OTHER"], "keep")
        status = credentials.status()
        self.assertTrue(status["all_set"])
        active = next(
            row for row in status["profiles"] if row["id"] == status["active_id"]
        )
        self.assertTrue(active["configured"])
        self.assertEqual(active["model"], model)
        self.assertIn(model, active["models"])
        self.assertEqual(active["base_url"], "")
        self.assertEqual(status["keys"]["API_KEY"]["length"], 0)
        self.assertTrue(status["keys"]["API_KEY"]["optional"])
        self.assertNotIn("secret", str(status))

    def test_switch_between_subscriptions_replaces_model_and_rechecks_cli(self):
        previous = self.save(
            id="default", name="订阅", protocol="agy", models=["gemini-extra"]
        )
        active = self.save(id="default", name="订阅", protocol="codex")
        self.reload()
        self.assertEqual(config.get_protocol(), "codex")
        self.assertEqual(config.get_model(), "gpt-5.4")
        self.assertEqual(config.get_base_url(), "")
        self.assertIsNone(config.get_api_key(required=False))
        self.assertEqual(active["profiles"][0]["models"], ["gpt-5.4"])
        self.assertNotEqual(
            active["profiles"][0]["capabilities_source"],
            previous["profiles"][0]["capabilities_source"],
        )
        self.catalog.return_value = [
            {"id": "gpt-5.4", "input_modalities": ["text", "image"]}
        ]
        result = credentials.verify_model_api(active["version"])
        self.catalog.assert_called_once_with("codex")
        self.assertTrue(result["capabilities"]["gpt-5.4"]["image_input"])
        self.assertIsNone(result["capabilities"]["gpt-5.4"]["image_output"])
        self.assertNotIn("old-secret", self.path.read_text(encoding="utf-8"))

    def test_inactive_save_switch_reload_and_restore_api_group(self):
        status = self.save(name="本机订阅", protocol="agy", model="", models=["extra"])
        key = status["profiles"][1]["id"]
        self.assertEqual(config.get_api_key(), "old-secret")
        self.assertTrue(status["profiles"][1]["configured"])
        self.save("activate_profile", id=key)
        self.assert_subscription()
        self.reload()
        self.assert_subscription()
        self.save("activate_profile", id="default")
        self.assertEqual(config.get_api_key(), "old-secret")
        self.assertEqual(config.get_base_url(), "https://old.test/v1")
        self.assertEqual(config.get_model(), "old")
        self.save("activate_profile", id=key, model="extra")
        self.assert_subscription("extra")
        self.catalog.assert_not_called()

    def test_same_group_conversion_drops_credentials_catalog_and_capabilities(self):
        old = self.save(
            id="default",
            name="主组",
            models=["old", "extra"],
            capabilities={"old": {"text_input": True}},
        )["profiles"][0]
        current = self.save(id="default", name="主组", protocol="agy")["profiles"][0]
        self.assert_subscription()
        self.assertEqual(current["models"], [DEFAULT])
        self.assertFalse(current["capabilities"])
        self.assertNotEqual(old["capabilities_source"], current["capabilities_source"])
        self.assertNotIn("old-secret", self.path.read_text(encoding="utf-8"))
        self.assertFalse(
            credentials.save(
                {
                    "action": "save_profile",
                    "id": "default",
                    "name": "主组",
                    "protocol": "openai_chat",
                    "version": credentials.status()["version"],
                }
            )["ok"]
        )
        self.assertFalse(credentials.discover_models({"protocol": "openai_chat"})["ok"])
        restored = self.save(
            id="default", name="主组", protocol="openai_chat", api_key="fresh-secret"
        )
        self.assertEqual(config.get_api_key(), "fresh-secret")
        self.assertEqual(restored["profiles"][0]["models"], [])
        self.catalog.assert_not_called()

    def test_subscription_forbids_api_fields_even_if_protocol_is_implicit(self):
        status = self.save(id="default", name="订阅", protocol="agy")
        saved = self.path.read_bytes()
        for field, value in [
            ("api_key", "other-secret"),
            ("base_url", "https://other.test"),
        ]:
            with self.subTest(field=field):
                payload = {"version": status["version"], "id": "default", field: value}
                results = [
                    credentials.discover_models(payload),
                    credentials.save(
                        {**payload, "action": "save_profile", "name": "订阅"}
                    ),
                    credentials.save({**payload, "action": "activate_profile"}),
                ]
                for result in results:
                    self.assertFalse(result["ok"])
                    self.assertNotIn("secret", str(result))
                self.assertEqual(self.path.read_bytes(), saved)
        self.catalog.assert_not_called()

    def test_discover_before_saving_and_verify_use_only_sanitized_cli_catalog(self):
        version = credentials.status()["version"]
        self.catalog.return_value = [
            {
                "id": DEFAULT,
                "text_input": True,
                "image_output": False,
                "debug": "old-secret",
            },
            {"id": DEFAULT},
            {"id": "invalid\nid"},
        ]
        with patch.object(config, "get_api_key") as get_key:
            discovery = credentials.discover_models(
                {"protocol": "agy", "version": version}
            )
            self.assertEqual(discovery["models"], [DEFAULT])
            self.assertEqual(discovery["base_url"], "")
            self.assertNotIn("secret", str(discovery))
            self.assertIs(discovery["capabilities"][DEFAULT]["text_input"], True)
            self.assertIs(discovery["capabilities"][DEFAULT]["image_output"], False)
            status = self.save(
                name="订阅",
                protocol="agy",
                activate=True,
                **{
                    k: discovery[k]
                    for k in ("models", "capabilities", "capabilities_source")
                },
            )
            self.reload()
            self.assertEqual(
                credentials.status()["profiles"][1]["capabilities"],
                discovery["capabilities"],
            )
            verified = credentials.verify_model_api(status["version"])
            self.assertEqual(verified["model"], DEFAULT)
            for key in (
                "models",
                "capabilities",
                "capabilities_source",
                "base_url",
                "protocol",
            ):
                self.assertEqual(verified[key], discovery[key])
            with self.assertRaises(storage.Conflict):
                credentials.verify_model_api(version)
            with self.assertRaises(storage.Conflict):
                credentials.discover_models({"protocol": "agy", "version": version})
            get_key.assert_not_called()
        self.assertEqual(self.catalog.call_args_list, [call("agy"), call("agy", model=DEFAULT)])

    def test_verification_errors_do_not_fall_back_to_http_or_leak_raw_output(self):
        self.save(name="订阅", protocol="agy", activate=True)
        self.catalog.side_effect = subscriptions.Error("请登录 agy")
        self.assertEqual(credentials.verify_model_api()["error"], "请登录 agy")
        self.catalog.side_effect = RuntimeError("private-secret")
        failed = credentials.discover_models({})
        self.assertFalse(failed["ok"])
        self.assertNotIn("secret", str(failed))

    def test_legacy_dry_run_clear_and_require_new_key_on_switch_back(self):
        original = self.path.read_bytes()
        for fields in [
            {"API_KEY": "secret"},
            {"API_BASE_URL": "https://old.test"},
            {"API_MODEL": "--help"},
        ]:
            self.assertFalse(credentials.save({"API_PROTOCOL": "agy", **fields})["ok"])
        dry = credentials.save({"API_PROTOCOL": "agy", "dry_run": True})
        self.assertEqual(dry["would_update"], sorted(FIELDS))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(config.get_api_key(), "old-secret")
        self.assertTrue(credentials.save({"API_PROTOCOL": "agy"})["ok"])
        self.assert_subscription()
        self.assertTrue(credentials.save({"API_MODEL": "custom"})["ok"])
        self.reload()
        self.assert_subscription("custom")
        self.assertFalse(credentials.save({"API_KEY": "other-secret"})["ok"])
        self.assertFalse(credentials.save({"API_PROTOCOL": "openai_chat"})["ok"])
        self.assertTrue(
            credentials.save({"API_PROTOCOL": "openai_chat", "API_KEY": "new-secret"})[
                "ok"
            ]
        )
        self.assertEqual(config.get_api_key(), "new-secret")
        self.assertEqual(config.get_model(), config.DEFAULT_MODEL)
        self.catalog.assert_not_called()

    def test_stale_environment_does_not_become_an_inactive_subscription_secret(self):
        self.path.write_text(
            "OTHER=keep\nexport API_KEY=old-secret\nAPI_PROTOCOL=agy\nAPI_BASE_URL=https://stale.test\n",
            encoding="utf-8",
        )
        self.reload()
        status = credentials.status()
        self.assertTrue(status["all_set"])
        self.assertNotIn("stale.test", str(status))
        self.assertEqual(status["keys"]["API_KEY"]["length"], 0)
        self.save(
            name="新组", protocol="openai_chat", api_key="fresh-secret", activate=True
        )
        content = self.path.read_text(encoding="utf-8")
        self.assertNotIn("old-secret", content)
        self.assertNotIn("stale.test", content)
        self.assertIn(profiles.PREFIX, content)
        self.save("activate_profile", id="default")
        self.assert_subscription()
        self.catalog.assert_not_called()


if __name__ == "__main__":
    unittest.main()
