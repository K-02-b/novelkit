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
        for name in ("API_BASE_URL", "API_KEY", "API_MODEL"):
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
        for name in ("API_BASE_URL", "API_KEY", "API_MODEL"):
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

    def test_damaged_groups_fail_closed(self):
        self.path.write_text(profiles.PREFIX + "{broken", encoding="utf-8")
        before = self.path.read_bytes()
        self.assertFalse(credentials.status()["ok"])
        self.assertFalse(
            credentials.save({"action": "save_profile", "name": "book"})["ok"]
        )
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
