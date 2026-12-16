"""Orchestration checks independent of provider SDKs and real credentials."""

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from novelkit import cover_store as store
from novelkit import llm, storage
from webpanel.services import cover_worker, covers, credentials, jobs, profiles


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 30), "darkblue").save(buffer, format="PNG")
    return buffer.getvalue()


def group(name, **meta):
    return profiles._profile(
        {
            "id": name,
            "name": name,
            "api_key": name + "-test-secret",
            "base_url": f"https://{name}.example/v1",
            "model": name,
            "models": [name],
            "capabilities": {name: meta},
        }
    )


class CoverStudio(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name) / "云 海#1%"
        self.work.mkdir()
        self.source = self.work / "1_origin.txt"
        self.source.write_text("灯塔亮了。" * 300, encoding="utf-8")
        self.groups = [
            group("global"),
            group(
                "story",
                max_input_tokens=3000,
                context_length=16384,
                max_output_tokens=600,
            ),
            group("art"),
        ]
        self.settings = {
            "summary": {
                "profile_id": "story",
                "model": "story",
                "api_key": "do-not-persist",
            },
            "image": {"profile_id": "art", "model": "art"},
        }
        changes = [
            patch.object(credentials, "_groups", return_value=("global", self.groups)),
            patch.object(credentials, "_read_env", return_value=""),
            patch.object(jobs, "active_job", return_value=None),
            patch.object(jobs, "start", return_value={"ok": True}),
        ]
        for change in changes:
            change.start()
            self.addCleanup(change.stop)

    def update(self, action, **fields):
        return covers.update(
            self.work,
            {"action": action, "version": store.read(self.work)["version"], **fields},
        )

    def upload(self, kind):
        return self.update(
            "upload", kind=kind, data=base64.b64encode(png()).decode(), name="test.png"
        )["assets"][-1]

    def start(self, action="generate", **extra):
        current = covers.view(self.work)
        self.update(
            action,
            **{
                "settings": self.settings,
                "summary": "海岛上的小说",
                "consent": True,
                "profile_version": profiles.public("global", self.groups)["version"],
                "source_version": current["plan"]["version"],
                **extra,
            },
        )
        args, kwargs = jobs.start.call_args
        task = json.loads(kwargs["private_input"])
        self.assertNotIn("secret", repr(args))
        self.assertNotIn("secret", json.dumps(store.read(self.work)))
        self.assertNotIn("do-not-persist", json.dumps(store.read(self.work)))
        return task

    def test_preflight_protects_writes_before_charging(self):
        self.assertRaises(storage.Conflict, self.start, profile_version="old")
        self.assertRaises(
            storage.Conflict, self.start, "summarize", source_version="old"
        )
        self.assertRaises(covers.Error, self.start, consent=1)
        self.assertRaises(covers.Error, self.start, summary="")
        self.assertRaises(
            covers.Error, self.start, source_id="bogus", instruction="换色"
        )
        self.settings["image"]["model"] = "story"
        self.assertRaises(covers.Error, self.start)
        self.assertFalse((self.work / ".covers").exists())
        jobs.start.assert_not_called()

    def test_draft_survives_missing_model_or_chapters(self):
        self.source.unlink()
        self.groups.clear()
        result = self.update(
            "save", summary="手工填写", brief="月光", settings=self.settings
        )
        self.assertIsNone(result["plan"])
        self.assertTrue(result["plan_error"])
        self.assertEqual(result["brief"], "月光")
        original = self.upload("content")
        self.assertIn("%23", original["url"])
        self.assertEqual(
            self.update("select", id=original["id"])["selected_id"], original["id"]
        )
        self.assertEqual(
            covers.asset(self.work, original["id"], False), (png(), "image/png", "png")
        )
        self.assertRaises(
            storage.Conflict, self.update, "save", version=result["version"]
        )
        self.assertRaises(covers.Error, self.update, "remove", id=original["id"])
        self.assertRaises(
            covers.Error, self.update, "upload", kind="generated", data=""
        )

    def test_subscription_tasks_only_send_protocol_and_use_the_native_image_tool(self):
        for profile, protocol in zip(self.groups[1:], ("agy", "codex")):
            profile.update(protocol=protocol, api_key="", base_url="")
        self.groups[2]["capabilities"]["art"]["image_output"] = False
        self.assertEqual(self.start("summarize")["client"], {"protocol": "agy"})
        self.assertEqual(self.start()["client"], {"protocol": "codex"})
        self.settings["image"]["mode"] = "chat"
        self.assertRaises(covers.Error, self.start)
        self.settings["image"] = {"profile_id": "story", "model": "story"}
        ids = [self.upload("content")["id"] for _ in range(3)]
        self.assertEqual(
            self.start(source_id=ids[0], instruction="修改")["client"],
            {"protocol": "agy"},
        )
        self.upload("genre")
        self.assertRaisesRegex(covers.Error, "3 张", self.start)

    def test_known_incompatible_models_and_responses_tool(self):
        self.groups[1] = group("story", text_output=False)
        self.assertRaises(covers.Error, self.start, "summarize")
        self.groups[2] = group("art", image_output=False)
        self.assertRaises(covers.Error, self.start)
        self.settings["image"]["mode"] = "responses"
        task = self.start()
        self.assertEqual(task["mode"], "responses")
        self.groups[2] = group("art", image_input=False)
        self.upload("genre")
        self.assertRaises(covers.Error, self.start)
        self.assertEqual(jobs.start.call_count, 1)

    def test_summary_uses_only_chosen_profile_and_checks_source(self):
        plan = covers.view(self.work, {"profile_id": ["story"], "model": ["story"]})[
            "plan"
        ]
        self.assertGreater(plan["calls"], covers.view(self.work)["plan"]["calls"])
        task = self.start("summarize")
        self.assertEqual(task["context_length"], 3000)
        self.assertEqual(task["max_output_tokens"], 600)
        self.assertEqual(task["client"]["api_key"], "story-test-secret")
        response = {
            "version": task["source_version"],
            "summary": "故事梗概",
            "brief": "风暴中的灯塔",
        }
        with patch.object(cover_worker.llm, "create_client") as client:
            call = client.return_value.chat.completions.create
            call.return_value = llm._build_chat_response(json.dumps(response))
            cover_worker.run(task)
            self.assertEqual(call.call_count, plan["calls"])
            client.assert_called_once_with(**task["client"])
            client.return_value.close.assert_called_once()
        self.assertFalse(covers.view(self.work)["stale"])
        self.source.write_text("另一段原文", encoding="utf-8")
        self.assertTrue(covers.view(self.work)["stale"])
        self.assertEqual(covers.view(self.work)["summary"], "故事梗概")

    def test_resume_consent_and_provider_scoping(self):
        task = self.start("summarize", completed=0)
        with patch.object(cover_worker.llm, "create_client") as client:
            call = client.return_value.chat.completions.create
            call.side_effect = [
                llm._build_chat_response('{"summary":"灯塔开门"}'),
                llm._build_chat_response("", finish_reason="content_filter"),
            ]
            with self.assertRaisesRegex(
                cover_worker.cover_summary.Error, "content_filter"
            ):
                cover_worker.run(task)
            self.assertEqual(call.call_count, 2)
        view = covers.view(self.work)
        self.assertEqual(view["plan"]["completed"], 1)
        self.assertEqual(view["summary"], "海岛上的小说")
        self.assertNotIn("灯塔开门", str(view))
        for invalid in (0, True, "1"):
            self.assertRaises(
                storage.Conflict, self.start, "summarize", completed=invalid
            )
        self.groups[1]["api_key"] = "changed-key"
        self.assertEqual(covers.view(self.work)["plan"]["completed"], 1)
        self.groups[1]["base_url"] = "https://other.example/v1"
        self.assertEqual(covers.view(self.work)["plan"]["completed"], 0)
        self.groups[1]["base_url"] = "https://story.example/v1"
        task = self.start("summarize", completed=1)
        (self.work / ".covers" / "summary-progress.json").unlink()
        with patch.object(cover_worker.llm, "create_client") as client:
            with self.assertRaisesRegex(cover_worker.cover_summary.Error, "断点已变更"):
                cover_worker.run(task)
            client.return_value.chat.completions.create.assert_not_called()

    def test_prompt_orders_roles_deduplicates_and_preserves_selected(self):
        genre = self.upload("genre")
        self.assertRaises(covers.Error, self.update, "select", id=genre["id"])
        self.assertRaises(
            covers.Error, self.start, source_id=genre["id"], instruction="复刻"
        )
        original = self.upload("content")
        self.update("select", id=original["id"])
        self.upload("content")
        task = self.start(
            source_id=original["id"], instruction="只把蓝天换成夕阳", summary=""
        )
        self.assertEqual(task["client"]["api_key"], "art-test-secret")
        with patch.object(
            cover_worker.cover_images, "generate", return_value=png()
        ) as generate:
            cover_worker.run(task)
        kwargs = generate.call_args.kwargs
        self.assertEqual(len(kwargs["references"]), 3)
        for phrase in ("图 1：本次修改底图", "图 2：同品类", "图 3：同内容", "夕阳"):
            self.assertIn(phrase, kwargs["prompt"])
        current = covers.view(self.work)
        self.assertEqual(current["selected_id"], original["id"])
        self.assertEqual(current["assets"][-1]["source_id"], original["id"])
        self.assertEqual(current["assets"][-1]["kind"], "generated")
        self.assertEqual(current["assets"][-1]["instruction"], task["instruction"])

    def test_concurrent_changes_during_model_call_cannot_be_overwritten(self):
        task = self.start()

        def concurrent_update(**kwargs):
            self.update("save", brief="其他设备上的新描述")
            return png()

        with patch.object(
            cover_worker.cover_images, "generate", side_effect=concurrent_update
        ):
            self.assertRaises(storage.Conflict, cover_worker.run, task)
        current = covers.view(self.work)
        self.assertEqual(current["brief"], "其他设备上的新描述")
        self.assertEqual(current["assets"], [])

    def test_damaged_output_and_untrusted_errors_keep_original(self):
        task = self.start()
        with patch.object(
            cover_worker.cover_images, "generate", return_value=b"invalid bytes"
        ):
            self.assertRaises(store.Error, cover_worker.run, task)
        output = io.StringIO()
        stdin = Mock(buffer=io.BytesIO(json.dumps(task).encode()))
        with (
            patch.object(
                cover_worker.cover_images,
                "generate",
                side_effect=RuntimeError("sensitive-provider-error"),
            ),
            patch("sys.stdin", stdin),
            patch("sys.stdout", output),
        ):
            self.assertEqual(cover_worker.main(), 1)
        self.assertNotIn("sensitive", output.getvalue())
        self.assertNotIn("secret", output.getvalue())
        self.assertFalse(covers.view(self.work)["assets"])

    def test_task_lock_blocks_edits_to_same_work(self):
        jobs.active_job.return_value = {"kind": "cover-image", "work": self.work.name}
        self.assertRaises(storage.Conflict, self.update, "save", summary="写入")
        jobs.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
