"""Observer lifecycle: fake replies and a local-only HTTP subprocess test."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_novelkit import FakeClient, FakeHTTPError, FakeResponse

from novelkit import config, observer, storage, story
from webpanel.services import jobs
from webpanel.services import observer as service

SOURCE = "月色如水。\n\n阿九是林舟的妹妹。"
FACT = {
    "paragraph": 2,
    "subject": "阿九",
    "kind": "relationship",
    "object": "林舟",
    "quote": "阿九是林舟的妹妹。",
    "value": "阿九是林舟的妹妹",
}


def reply(*facts):
    return FakeResponse(json.dumps({"facts": facts}))


class ObserverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "雾灯"
        self.work.mkdir()
        self.source = self.work / "2_origin.txt"
        self.source.write_text(SOURCE, encoding="utf-8")
        contexts = contextlib.ExitStack()
        self.addCleanup(contexts.close)
        contexts.enter_context(contextlib.redirect_stdout(io.StringIO()))
        contexts.enter_context(
            patch.dict(
                os.environ,
                {
                    "API_KEY": "temporary",
                    "API_BASE_URL": "http://127.0.0.1:1/v1",
                    "API_MODEL": "observer-test",
                    "NOVELKIT_WORKSPACE": str(self.root),
                },
            )
        )
        contexts.enter_context(patch.object(jobs, "_JOB_DIR", self.root / "logs"))
        contexts.enter_context(patch.object(jobs, "_JOBS", {}))
        contexts.enter_context(patch.object(jobs, "_ORDER", []))

    def test_plan_sparse_chapters_large_paragraphs(self):
        (self.work / "0_origin.txt").write_text("简介", encoding="utf-8")
        (self.work / "3_origin.txt").write_text("   ")
        long = "开头\n" + "长" * 12001 + "\n结束"
        (self.work / "99_origin.txt").write_text(long, encoding="utf-8")
        self.assertEqual(list(observer.plan(self.work).pending), [0, 2, 99])
        task = observer.plan(self.work, start=1, end=3)
        self.assertEqual(list(task.pending), [2])
        self.assertEqual(task.estimate["calls"], 1)
        self.assertEqual(task.estimate["characters"], len(SOURCE.replace("\n", "")))
        pieces = list(observer.chunks(long))
        self.assertTrue(all(sum(map(len, p.values())) <= 6000 for p in pieces))
        self.assertEqual("".join(p.get(2, "") for p in pieces), "长" * 12001)
        self.assertEqual(pieces[-1][3], "结束")
        self.assertEqual(
            observer.plan(self.work, start=99).estimate["calls"], len(pieces)
        )
        for opts in (
            {"start": -1},
            {"end": True},
            {"force": 1},
            {"start": 9, "end": 3},
        ):
            with self.assertRaises(observer.Error):
                observer.plan(self.work, **opts)

    def test_only_supported_fields_and_direct_quotes_reach_storage(self):
        result = reply(
            dict(FACT, approved=True, status="approved", chapter=1, known_by=["甲"]),
            dict(FACT, paragraph=1),
            dict(FACT, paragraph=True),
            dict(FACT, object="阿九"),
            dict(FACT, quote="伪造"),
            dict(FACT, subject="无名氏"),
            dict(FACT, kind="preference"),
            dict(FACT, object=["林舟"]),
            dict(FACT, value="错\x00误"),
            dict(FACT, value="多行\n错误"),
            dict(FACT, value="错\udfff误"),
            None,
        )
        client = FakeClient([FakeHTTPError("response_format unsupported", 400), result])
        with patch.object(story, "add_drafts", return_value=1) as persist:
            self.assertEqual(observer.run(observer.plan(self.work), client), 1)
            persist.assert_called_once_with(self.work, [dict(FACT, chapter=2)])
        calls = client.chat.completions.calls
        self.assertNotIn("response_format", calls[1])
        self.assertEqual(
            json.loads(calls[1]["messages"][1]["content"])["2"], FACT["quote"]
        )

    def test_mid_job_retry_skips_only_completed_sources(self):
        other = self.work / "900_origin.txt"
        other.write_text("次日。", encoding="utf-8")
        with self.assertRaises(observer.Error):
            observer.run(observer.plan(self.work), FakeClient([reply(), reply(FACT)]))
        task = observer.plan(self.work)
        self.assertEqual(task.estimate["skipped"], 1)
        self.assertEqual(list(task.pending), [900])
        observer.run(task, FakeClient([reply()]))
        (self.work / "900_translated.txt").write_text("The next day.")
        self.assertEqual(observer.plan(self.work).pending, {})
        self.assertEqual(list(observer.plan(self.work, force=True).pending), [2, 900])
        other.write_text("明日。", encoding="utf-8")
        self.assertEqual(list(observer.plan(self.work).pending), [900])

    def test_stale_replies_are_not_written(self):
        task = observer.plan(self.work)

        def change(client, **_):
            self.source.write_text("变了。", encoding="utf-8")
            return reply(FACT)

        with (
            patch.object(story, "add_drafts") as persist,
            patch.object(observer.llm, "call_chat", side_effect=change) as call,
        ):
            with self.assertRaises(storage.Conflict):
                observer.run(task, FakeClient([]))
            with self.assertRaises(storage.Conflict):
                observer.run(task, FakeClient([]))
            self.assertEqual(call.call_count, 1)
            persist.assert_not_called()
            self.assertFalse((self.work / observer.PROGRESS).exists())

    def test_symlinks_and_corrupt_progress_fail_closed(self):
        progress = self.work / observer.PROGRESS
        progress.write_text("[]")
        with self.assertRaises(observer.Error):
            observer.plan(self.work)
        progress.unlink()
        if os.name != "nt":
            (self.work / "3_origin.txt").symlink_to(self.source)
            with self.assertRaises(observer.Error):
                observer.plan(self.work)
            (self.work / "3_origin.txt").unlink()
            progress.symlink_to(self.source)
            with self.assertRaises(observer.Error):
                observer.plan(self.work)

    def test_confirmation_is_bound_to_content_and_model(self):
        with patch.object(jobs, "start") as start:
            estimate = service.request(self.work, {"action": "estimate"})["estimate"]
            payload = {"action": "start", "version": estimate["version"], "consent": 1}
            with self.assertRaises(observer.Error):
                service.request(self.work, payload)
            payload["consent"] = True
            with (
                patch.object(config, "get_base_url", return_value="another"),
                self.assertRaises(storage.Conflict),
            ):
                service.request(self.work, payload)
            self.source.write_text("新内容。", encoding="utf-8")
            with self.assertRaises(storage.Conflict):
                service.request(self.work, payload)
            start.assert_not_called()

    def test_translation_observer_requires_explicit_opt_in(self):
        with patch.object(jobs, "start") as start:
            jobs.start_translate("雾灯", "2")
            self.assertIsNone(start.call_args.kwargs["after_success"])
            jobs.start_translate("雾灯", "2", observe=True)
            argv = start.call_args.kwargs["after_success"]
            self.assertIn("--chapters=2", argv)
            self.assertIn(observer.plan(self.work).estimate["version"], argv)

    def wait_job(self, job):
        self.assertTrue(job["ok"], job)
        ident = job["job"]["id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            result = jobs.get(ident)
            if result["state"] != "running":
                return result
            time.sleep(0.02)
        jobs.cancel(ident)
        self.fail("后台任务未结束")

    def test_followup_uses_same_job_only_after_success(self):
        failed = [sys.executable, "-c", "raise SystemExit(1)"]
        success = [sys.executable, "-c", "print('executed')"]
        job = self.wait_job(jobs.start("translate", failed, after_success=success))
        self.assertEqual(job["state"], "failed")
        self.assertNotIn("executed", job["log"])
        job = self.wait_job(jobs.start("translate", success, after_success=failed))
        self.assertEqual(job["state"], "done")
        self.assertIn("译文已保留", job["log"])

    def test_followup_is_cancellable(self):
        follow = [
            sys.executable,
            "-u",
            "-c",
            "import time; print('observer-ready'); time.sleep(30)",
        ]
        job = jobs.start(
            "translate", [sys.executable, "-c", "pass"], after_success=follow
        )
        ident = job["job"]["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and "observer-ready" not in jobs.log_tail(
            ident
        ):
            time.sleep(0.02)
        self.assertTrue(jobs.cancel(ident)["ok"])
        result = self.wait_job(job)
        self.assertEqual(result["state"], "cancelled")
        self.assertIn("剧情提取已取消", result["label"])

    @unittest.skipUnless(importlib.util.find_spec("openai"), "requires OpenAI client")
    def test_full_translation_followed_by_failed_then_successful_extraction(self):
        from test_local_api import start_server

        lines = ["Moonlight shimmered.", "A-Jiu was Lin Zhou's younger sister."]
        # Translation is valid but the response lacks the observer's facts array.
        data = {"translated_content": lines}
        server, state, url = start_server("ok", reply=json.dumps(data))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["API_BASE_URL"] = url
        result = self.wait_job(jobs.start_translate("雾灯", "2", observe=True))
        self.assertEqual(result["state"], "done", result["log"])
        self.assertIn("译文已保存，剧情提取未完成", result["label"])
        translated = self.work / "2_translated.txt"
        self.assertEqual(translated.read_text(encoding="utf-8").splitlines(), lines)
        self.assertFalse((self.work / observer.PROGRESS).exists())
        self.assertEqual(len(state.bodies), 2)
        state.reply = json.dumps(dict(data, facts=[FACT]))
        result = self.wait_job(
            jobs.start_translate("雾灯", "2", observe=True, force=True)
        )
        self.assertEqual(result["state"], "done", result["log"])
        self.assertIn("新增 1 条", result["log"])
        self.assertEqual(len(state.bodies), 4)
        self.assertEqual(story.book(self.work)["items"][0]["status"], "pending")
        self.assertEqual(translated.read_text(encoding="utf-8").splitlines(), lines)

    @unittest.skipUnless(importlib.util.find_spec("openai"), "requires OpenAI client")
    def test_subprocess_uses_confirmed_source_only(self):
        from test_local_api import start_server

        server, state, url = start_server("ok", reply=json.dumps({"facts": [FACT]}))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["API_BASE_URL"] = url
        (self.work / "2_translated.txt").write_text("Private English text.")
        (self.work / "3_origin.txt").write_text("后文。", encoding="utf-8")
        options = {"action": "estimate", "end": 2}
        estimate = service.request(self.work, options)["estimate"]
        job = self.wait_job(
            service.request(
                self.work,
                dict(
                    options, action="start", consent=True, version=estimate["version"]
                ),
            )
        )
        self.assertEqual(job["state"], "done", job["log"])
        self.assertIn("新增 1 条", job["log"])
        self.assertNotIn("Private English text", str(state.bodies))
        self.assertNotIn("后文。", state.bodies[0]["messages"][1]["content"])
        self.assertEqual(len(state.bodies), 1)
        self.assertEqual(observer.plan(self.work).estimate["skipped"], 1)


if __name__ == "__main__":
    unittest.main()
