"""Capability hints are never inferred from models' names or provider messages."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import config, llm
from webpanel.services import credentials, profiles
from webpanel.services import model_capabilities as caps


class Capabilities(unittest.TestCase):
    def test_openrouter_architecture_and_limits(self):
        result = caps.extract(
            {
                "architecture": {
                    "input_modalities": ["image", "text", "audio"],
                    "output_modalities": ["text"],
                },
                "context_length": 131072,
                "top_provider": {
                    "max_completion_tokens": 8192,
                    "context_length": 32768,
                },
                "description": "never return this",
            }
        )
        self.assertEqual(
            result,
            {
                "image_input": True,
                "image_output": False,
                "text_input": True,
                "text_output": True,
                "context_length": 131072,
                "max_output_tokens": 8192,
                "max_input_tokens": None,
            },
        )

    def test_missing_data_does_not_guess_from_id(self):
        result = caps.extract(
            {
                "id": "vision-text-to-image-128k",
                "modalities": ["image", "text"],
                "max_tokens": 1024,
            }
        )
        self.assertTrue(all(value is None for value in result.values()))
        self.assertIsNone(caps.extract({"input_modalities": ["unknown"]})["text_input"])

    def test_sdk_model_attributes_and_explicit_false(self):
        model = SimpleNamespace(
            model_extra={"contextWindow": "64000"},
            capabilities=SimpleNamespace(
                image_input={"supported": False}, supports_image_generation=True
            ),
            input_modalities=["text", "image"],
            limits={"outputTokenLimit": 4000, "inputTokenLimit": 50000},
        )
        result = caps.extract(model)
        self.assertIs(result["image_input"], False)
        self.assertIs(result["image_output"], True)
        self.assertIs(result["text_input"], True)
        self.assertIsNone(result["text_output"])
        self.assertEqual(result["context_length"], 64000)
        self.assertEqual(result["max_input_tokens"], 50000)
        self.assertEqual(result["max_output_tokens"], 4000)

    def test_nested_shapes_and_directional_lists(self):
        for fields in (
            {"architecture": {"modality": "text->text+image"}},
            {"capabilities": {"input": ["text"], "output": ["image"]}},
            {"model_info": {"supports_vision": False, "supports_image_output": True}},
            {"modalities": {"input": ["text"], "output": ["text", "image"]}},
            {"modalities": {"image": {"input": False, "output": True}}},
            {"capabilities": {"vision": "false", "image_generation": True}},
            {"inputModalities": ["TEXT"], "outputModalities": {"image": True}},
        ):
            with self.subTest(fields=fields):
                parsed = caps.extract(fields)
                self.assertIs(parsed["image_input"], False)
                self.assertIs(parsed["image_output"], True)
        result = caps.extract({"capabilities": ["vision", "tools"]})
        self.assertIs(result["image_input"], True)
        self.assertIsNone(result["image_output"])
        result = caps.extract({"max_input_tokens": 200000, "max_tokens": 64000})
        self.assertEqual(result["max_output_tokens"], 64000)
        self.assertIsNone(result["context_length"])

    def test_invalid_values_are_unknown_and_do_not_echo_strings(self):
        for value in (True, -1, 0, 3.5, 10**12, "128k", "secret", ["secret"], {}):
            result = caps.extract(
                {
                    "max_output_tokens": value,
                    "context_length": value,
                    "image_input": "secret",
                    "text_input": ["secret"],
                }
            )
            self.assertTrue(all(v is None for v in result.values()))

    def test_save_allowlist_and_bounds(self):
        saved = caps.validated(
            {
                "m": {"text_input": False, "api_key": "secret"},
                "deleted": {"context_length": 500},
            },
            ["m"],
        )
        self.assertNotIn("deleted", saved)
        self.assertNotIn("secret", json.dumps(saved))
        self.assertIs(saved["m"]["text_input"], False)
        for fields in (
            {"text_input": 1},
            {"text_input": "false"},
            {"context_length": False},
            {"context_length": -100},
            "secret",
        ):
            with self.assertRaises(ValueError):
                caps.validated({"m": fields}, ["m"])
        with self.assertRaises(ValueError):
            caps.validated({str(i): {} for i in range(501)}, ["m"])


class CatalogTests(unittest.TestCase):
    def test_page_shapes_limit_and_secret_filter(self):
        entries = [
            SimpleNamespace(id="m", model_extra={"image_input": True}, dump="secret"),
            {"id": "m"},
            {"id": "secret"},
            {"id": "bad id"},
            {"id": "n-secret"},
            "bare",
        ]
        for page in (
            entries,
            {"data": entries},
            {"models": entries},
            {"data": {"list": entries}},
            SimpleNamespace(data=entries),
        ):
            names, metadata = profiles.catalog(page, "secret")
            self.assertEqual(names, ["m", "bare"])
            self.assertEqual(profiles.discovered(page, "secret"), names)
            self.assertIs(metadata["m"]["image_input"], True)
            self.assertNotIn("secret", json.dumps(metadata))
        names, metadata = profiles.catalog([str(i) for i in range(600)], "")
        self.assertEqual(len(metadata), len(names))
        self.assertEqual(len(names), 500)

    def test_sdk_bare_array_and_standard_envelope(self):
        import httpx
        import openai

        models = [{"id": "multimodal", "architecture": {"input_modalities": ["image"]}}]
        for payload in (models, {"data": models}):
            transport = httpx.MockTransport(
                lambda req, data=payload: httpx.Response(200, json=data)
            )
            with openai.OpenAI(
                api_key="testkey", http_client=httpx.Client(transport=transport)
            ) as sdk:
                names, metadata = credentials._model_catalog(sdk, "testkey")
                self.assertEqual(names, ["multimodal"])
                self.assertIs(metadata["multimodal"]["image_input"], True)
                self.assertIs(metadata["multimodal"]["text_input"], False)


class ProfileCapabilities(unittest.TestCase):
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
        self.fields = ("API_BASE_URL", "API_MODEL", "API_KEY", "API_PROTOCOL")
        for key in self.fields:
            os.environ.pop(key, None)
        self.path.write_text(
            "API_KEY=testkey\nAPI_BASE_URL=https://first.test/v1\nAPI_MODEL=m\n"
        )
        config.load_env(self.path)

    def save(self, **updates):
        status = credentials.status()
        result = credentials.save(
            {
                "action": "save_profile",
                "id": "default",
                "name": "默认配置",
                "version": status["version"],
                **updates,
            }
        )
        self.assertTrue(result["ok"], result.get("error"))
        self.assertNotIn("testkey", json.dumps(result))
        return result["status"]["profiles"][0]

    def test_verified_or_new_models_survive_save_reload_and_changes(self):
        with patch.object(llm, "create_client") as factory:
            factory.return_value.models.list.return_value = {
                "data": [
                    {"id": "m", "supports_vision": False, "description": "testkey"},
                    {"id": "extra", "text_output": True},
                ]
            }
            reply = credentials.verify_model_api()
            self.assertEqual(reply["models"], ["m", "extra"])
            self.assertNotIn("testkey", json.dumps(reply))
            self.assertIs(reply["capabilities"]["m"]["image_input"], False)
            stored = self.save(
                **{
                    k: reply[k]
                    for k in ("models", "capabilities", "capabilities_source")
                }
            )
            self.assertEqual(stored["capabilities"], reply["capabilities"])
            for field in self.fields:
                os.environ.pop(field, None)
            config.load_env(self.path)
            self.assertEqual(credentials.status()["profiles"][0], stored)
            # Model removal and subsequent manual restoration don't revive its hints.
            self.save(models=["m"])
            self.assertEqual(
                set(self.save(models=reply["models"])["capabilities"]), {"m"}
            )
            switched = self.save(protocol="openai_responses")
            self.assertFalse(switched["capabilities"])
            changed = {
                "protocol": "openai_chat",
                "base_url": "https://next.test/v1",
                "api_key": "nextkey",
            }
            unsaved = credentials.discover_models(changed)
            self.assertNotEqual(
                unsaved["capabilities_source"], reply["capabilities_source"]
            )
            self.assertEqual(unsaved["capabilities"], reply["capabilities"])
            again = self.save(
                **changed,
                capabilities=unsaved["capabilities"],
                capabilities_source=unsaved["capabilities_source"],
            )
            self.assertEqual(again["capabilities"], unsaved["capabilities"])
            self.assertFalse(
                self.save(base_url="https://third.test/v1", api_key="otherkey")[
                    "capabilities"
                ]
            )

    def test_reloading_active_endpoint_and_inactive_group(self):
        self.save(capabilities={"m": {"image_input": True}})
        self.save(
            id="",
            name="第二组",
            model="n",
            api_key="newkey",
            activate=True,
            capabilities={"n": {"image_input": False}},
        )
        first, second = credentials.status()["profiles"]
        self.assertIs(first["capabilities"]["m"]["image_input"], True)
        self.assertIs(second["capabilities"]["n"]["image_input"], False)
        os.environ["API_BASE_URL"] = "https://override.test/v1"
        first, second = credentials.status()["profiles"]
        self.assertIs(first["capabilities"]["m"]["image_input"], True)
        self.assertFalse(second["capabilities"])


if __name__ == "__main__":
    unittest.main()
