"""Refresh saved catalogs without changing a provider, active model or credential."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import config, llm, storage, subscriptions
from webpanel.services import credentials, jobs, profiles


class RefreshModels(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / ".env"
        self.path.write_text(
            "# Keep this comment\nOTHER=untouched\n"
            'export API_KEY="active-secret"\nAPI_BASE_URL=https://live.test/v1\n'
            "API_MODEL=prime\nAPI_PROTOCOL=openai_chat\n",
            encoding="utf-8",
        )
        for change in (
            patch.object(credentials, "ENV_PATH", self.path),
            patch.dict(os.environ),
            patch.object(config, "_ENV_LOADED", True),
        ):
            change.start()
            self.addCleanup(change.stop)
        for field in ("API_KEY", "API_BASE_URL", "API_MODEL", "API_PROTOCOL"):
            os.environ.pop(field, None)
        client = patch.object(llm, "create_client")
        self.client = client.start()
        self.addCleanup(client.stop)
        self.list_models = self.client.return_value.models.list
        source = patch.object(subscriptions, "catalog")
        self.source = source.start()
        self.addCleanup(source.stop)

    def save(self, **fields):
        response = credentials.save(
            {
                "action": "save_profile",
                "version": credentials.status()["version"],
                "name": "备用",
                **fields,
            }
        )
        self.assertTrue(response["ok"], response.get("error"))
        return response["status"]["profiles"][-1]["id"]

    def refresh(self, group_id="default", **options):
        response = credentials.refresh_models(
            {"version": credentials.status()["version"], "id": group_id, **options}
        )
        self.assertNotIn("secret", str(response))
        return response

    def test_upgrade_id_only_profile_without_touching_active_settings(self):
        legacy = self.path.read_bytes()
        self.assertFalse(credentials.status()["profiles"][0]["capabilities"])
        self.list_models.return_value = {
            "data": [
                {
                    "id": "prime",
                    "architecture": {
                        "input_modalities": ["text", "image"],
                        "output_modalities": ["image"],
                    },
                    "context_length": 64000,
                    "description": "active-secret",
                },
                {"id": "prime"},
            ]
        }
        first = self.refresh()
        self.assertTrue(first["ok"] and first["changed"])
        self.assertEqual((first["count"], first["added"], first["removed"]), (1, 0, 0))
        self.assertFalse(first["missing_current"])
        self.assertEqual(first["image_info"], 1)
        group = first["status"]["profiles"][0]
        self.assertEqual(group["models"], ["prime"])
        caps = group["capabilities"]["prime"]
        self.assertTrue(caps["image_input"] and caps["image_output"])
        self.assertEqual(caps["context_length"], 64000)
        self.assertEqual(
            self.path.read_bytes().split(profiles.PREFIX.encode())[0], legacy
        )
        self.assertNotIn("API_KEY", os.environ)
        self.assertEqual(credentials.status(), first["status"])
        with patch.object(credentials, "_write", side_effect=AssertionError):
            same = self.refresh()
            self.assertFalse(same["changed"])
            self.assertEqual(same["status"]["version"], first["status"]["version"])
        # An ID-only response must not invent or retain unsupported hints.
        self.list_models.return_value = ["prime"]
        unknown = self.refresh()
        self.assertTrue(unknown["changed"])
        self.assertEqual(unknown["image_info"], 0)
        row = unknown["status"]["profiles"][0]["capabilities"]["prime"]
        self.assertTrue(all(v is None for v in row.values()))
        self.assertEqual(self.list_models.call_count, 3)
        self.assertEqual(self.client.return_value.close.call_count, 3)

    def test_standby_keeps_custom_ids_and_only_prunes_missing_catalog_entries_on_request(
        self,
    ):
        key = self.save(
            model="chosen",
            models=["custom", "retired", "still-here"],
            capabilities={
                "chosen": {},
                "retired": {"image_output": True},
                "still-here": {},
            },
            api_key="standby-secret",
            base_url="https://other.test/v1",
        )
        before = credentials.status()
        self.list_models.return_value = {"data": ["still-here", "new"]}
        response = self.refresh(key)
        self.assertEqual(self.client.call_args.kwargs["api_key"], "standby-secret")
        self.assertEqual(
            self.client.call_args.kwargs["base_url"], "https://other.test/v1"
        )
        self.assertTrue(response["missing_current"])
        self.assertEqual(
            (response["added"], response["removed"], response["missing"]), (1, 0, 1)
        )
        status = response["status"]
        self.assertEqual(status["active_id"], before["active_id"])
        self.assertEqual(status["profiles"][0], before["profiles"][0])
        standby = status["profiles"][1]
        self.assertEqual(
            standby["models"], ["chosen", "custom", "retired", "still-here", "new"]
        )
        self.assertTrue(standby["capabilities"]["retired"]["image_output"])
        pruned = self.refresh(key, prune=True)
        self.assertEqual((pruned["removed"], pruned["missing"]), (1, 0))
        kept = pruned["status"]["profiles"][1]
        self.assertEqual(kept["models"], ["chosen", "custom", "still-here", "new"])
        self.assertNotIn("retired", kept["capabilities"])
        self.assertEqual(config.get_api_key(), "active-secret")
        self.assertEqual(config.get_model(), "prime")

    def test_image_info_counts_explicit_negative_flags_but_not_unknown(self):
        self.list_models.return_value = [
            {"id": "text-only", "image_input": False, "image_output": False},
            {"id": "cannot-draw", "image_output": False},
            {"id": "vision", "image_input": True},
            {"id": "unannotated", "text_output": True},
            {"id": "vision"},
        ]
        result = self.refresh()
        self.assertEqual((result["count"], result["image_info"]), (4, 3))

    def test_current_blank_is_not_replaced_or_pruned(self):
        self.save(
            id="default",
            model="",
            models=[config.DEFAULT_MODEL, "a"],
            capabilities={config.DEFAULT_MODEL: {}, "a": {}},
        )
        self.list_models.return_value = ["next"]
        result = self.refresh(prune=True)
        group = result["status"]["profiles"][0]
        self.assertEqual(group["model"], "")
        self.assertEqual(group["models"], [config.DEFAULT_MODEL, "next"])
        self.assertTrue(result["missing_current"])
        self.assertEqual(os.environ["API_MODEL"], "")

    def test_incomplete_catalogs_never_prune(self):
        self.save(id="default", models=["keep"], capabilities={"keep": {}})
        for payload in (
            {"data": ["a"], "has_more": True},
            {"data": {"models": ["b"], "nextCursor": "secret"}},
            {"list": ["c"], "links": {"next": "https://other.test"}},
            {"data": ["d"], "pagination": {"total": 10}},
            ["e", "bad\nid", "active-secret"],
            [str(i) for i in range(510)],
        ):
            with self.subTest(payload=type(payload)):
                self.list_models.return_value = payload
                result = self.refresh(prune=True)
                self.assertTrue(result["ok"] and result["truncated"])
                self.assertEqual(result["removed"], 0)
                models = result["status"]["profiles"][0]["models"]
                self.assertIn("keep", models)
                self.assertLessEqual(len(models), 500)
        self.assertEqual(len(models), 500)
        self.assertEqual(result["count"], 500)

    def test_invalid_empty_or_failed_requests_do_not_write(self):
        before = self.path.read_bytes()
        for payload in (
            [],
            None,
            {"data": []},
            {"error": "active-secret", "data": ["backup"]},
            ["active-secret", "bad id"],
            {"wrong": [{"id": "backup"}]},
        ):
            self.list_models.return_value = payload
            self.assertFalse(self.refresh(prune=True)["ok"])
        self.list_models.side_effect = llm.ProtocolHTTPError(404, "active-secret")
        self.assertTrue(self.refresh()["unsupported"])
        self.client.side_effect = RuntimeError("active-secret")
        self.assertFalse(self.refresh()["ok"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.path.parent / ".env.bak").exists())

    def test_only_explicit_versioned_saved_targets_accepted(self):
        for fields in (
            {"id": ""},
            {"id": None},
            {"version": ""},
            {"version": None},
            {"prune": 1},
            {"base_url": "https://other.test"},
            {"api_key": "active-secret"},
            {"protocol": "codex"},
            {"activate": True},
        ):
            with self.subTest(fields=tuple(fields)):
                self.assertFalse(self.refresh(**fields)["ok"])
        self.assertRaises(storage.Conflict, self.refresh, "missing")
        self.assertRaises(storage.Conflict, self.refresh, version="stale")
        with patch.object(jobs, "active_job", return_value={"state": "running"}):
            self.assertRaises(storage.Conflict, self.refresh)
        self.client.assert_not_called()
        self.source.assert_not_called()

    def test_job_starting_during_fetch_prevents_write(self):
        self.list_models.return_value = ["other"]
        before = self.path.read_bytes()
        with patch.object(jobs, "active_job", side_effect=[None, {"state": "running"}]):
            self.assertRaises(storage.Conflict, self.refresh)
        self.list_models.assert_called_once()
        self.assertEqual(self.path.read_bytes(), before)

    def test_fetch_releases_lock_and_discards_stale_result(self):
        started, release = threading.Event(), threading.Event()

        def wait_for_edit():
            started.set()
            if not release.wait(5):
                raise RuntimeError("edit blocked")
            return ["stale"]

        self.list_models.side_effect = wait_for_edit
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.refresh)
            try:
                self.assertTrue(started.wait(5))
                self.save(id="default", model="other")
            finally:
                release.set()
            self.assertRaises(storage.Conflict, future.result)
        self.assertEqual(credentials.status()["profiles"][0]["model"], "other")
        self.assertNotIn("stale", self.path.read_text(encoding="utf-8"))

    def test_subscription_refresh_only_uses_saved_protocol(self):
        for protocol in ("agy", "codex"):
            with self.subTest(protocol=protocol):
                key = self.save(name=protocol, protocol=protocol)
                self.source.return_value = [{"id": "vision", "image_input": True}]
                result = self.refresh(key)
                self.source.assert_called_with(protocol)
                self.assertTrue(result["ok"] and result["changed"])
                self.assertEqual(result["status"]["active_id"], "default")
                group = result["status"]["profiles"][-1]
                self.assertTrue(group["capabilities"]["vision"]["image_input"])
                self.assertEqual(group["model"], config.default_model(protocol))
        self.source.side_effect = RuntimeError("private-secret")
        self.assertFalse(self.refresh(key)["ok"])
        self.client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
