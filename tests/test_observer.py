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
from webpanel.services import credentials, jobs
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
                    "API_PROTOCOL": "openai_chat",
                    "API_BASE_URL": "http://127.0.0.1:1/v1",
                    "API_MODEL": "observer-test",
                    "NOVELKIT_WORKSPACE": str(self.root),
                },
            )
        )
        contexts.enter_context(patch.object(config, "_ENV_LOADED", True))
        contexts.enter_context(
            patch.object(credentials, "ENV_PATH", self.root / ".env")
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
            persist.assert_called_once()
            self.assertEqual(
                persist.call_args.args, (self.work, [dict(FACT, chapter=2)])
            )
            self.assertTrue(callable(persist.call_args.kwargs["on_insert"]))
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

    def saved_selection(self, **fields):
        result = credentials.save(
            {
                "action": "save_profile",
                "name": "剧情分析",
                "version": credentials.status()["version"],
                "model": "default-model",
                "models": ["analysis-model", "observer-test"],
                **fields,
            }
        )
        self.assertTrue(result["ok"], result.get("error"))
        status = result["status"]
        return {
            "profile_id": status["profiles"][-1]["id"],
            "model": "analysis-model",
            "profile_version": status["version"],
        }

    def test_confirmation_binds_group_model_and_credential_revision(self):
        selection = self.saved_selection(api_key="private-key")
        estimate = service.request(
            self.work, {"action": "estimate", **selection, "model": "observer-test"}
        )["estimate"]
        self.assertEqual(estimate["model"], "observer-test")
        self.assertNotIn("private-key", str(estimate))
        start = {
            "action": "start",
            "version": estimate["version"],
            "consent": True,
        }
        with patch.object(jobs, "start") as queue:
            # Switching models, changing groups with the same model name, or
            # dropping the entire selection must all require fresh consent.
            for choice in (
                selection,
                dict(selection, profile_id="default", model="observer-test"),
                {},
            ):
                with self.subTest(choice=choice), self.assertRaises(storage.Conflict):
                    service.request(self.work, {**start, **choice})
            updated = self.saved_selection(
                id=selection["profile_id"], api_key="rotated-key"
            )
            for choice in (selection, updated):
                with self.assertRaises(storage.Conflict):
                    service.request(
                        self.work, {**start, **choice, "model": "observer-test"}
                    )
            queue.assert_not_called()

    def test_recheck_budget_is_independently_bound_to_authorized_range(self):
        from novelkit import story_recheck

        profile = self.saved_selection(api_key="private-key")
        for n in (3, 4):
            (self.work / f"{n}_origin.txt").write_text(
                "林舟和阿九在船头相遇。", encoding="utf-8"
            )
        observer.run(
            observer.plan(self.work), FakeClient([reply(FACT), reply(), reply()])
        )
        first = story.book(self.work)
        story.update(
            self.work,
            {
                "version": first["version"],
                "action": "approve",
                "ids": [first["items"][0]["id"]],
            },
        )
        params = dict(profile, action="estimate", recheck_budget=1)
        estimate = service.request(self.work, params)["estimate"]
        self.assertEqual(estimate["recheck"]["chapters"], [3, 4])
        self.assertEqual(estimate["recheck"]["max_calls"], 1)
        self.assertEqual(estimate["calls"], 0)
        for bad in (True, -1, 101, 1.5, "1", None):
            with self.subTest(bad=bad), self.assertRaises(observer.Error):
                service.request(self.work, dict(params, recheck_budget=bad))
        with self.assertRaises(observer.Error):
            service.request(self.work, {"action": "estimate", "recheck_budget": 1})
        start = dict(params, action="start", version=estimate["version"], consent=True)
        with patch.object(jobs, "start") as queue:
            for change in ({"end": 3}, {"recheck_budget": 2}, {"recheck_budget": 0}):
                with self.assertRaises(storage.Conflict):
                    service.request(self.work, {**start, **change})
            queue.assert_not_called()

        def run(budget, client, **scope):
            task = observer.plan(self.work, selection=profile, **scope)
            story_recheck.estimate(task, budget)
            return story_recheck.run(task, client)

        client = FakeClient([reply()])
        run(0, client)
        self.assertFalse(client.chat.completions.calls)
        run(1, client)
        self.assertEqual(len(client.chat.completions.calls), 1)
        self.assertEqual(story.book(self.work)["recheck_chapters"], [4])
        run(10, client, end=3)
        self.assertEqual(len(client.chat.completions.calls), 1)
        failed = FakeClient([FakeHTTPError("private-key", 503)])
        with self.assertRaises(observer.Error) as result:
            run(1, failed)
        self.assertNotIn("private-key", str(result.exception))
        self.assertEqual(len(failed.chat.completions.calls), 1)
        self.assertEqual(story.book(self.work)["recheck_chapters"], [4])
        run(1, FakeClient([reply()]))
        self.assertFalse(story.book(self.work)["recheck_chapters"])

    def test_automatic_review_requires_separate_unchanged_consent(self):
        profile = self.saved_selection(api_key="review-secret")
        review = {
            "mode": "smart",
            "model": "observer-test",
            "profile_id": profile["profile_id"],
        }
        params = {**profile, "action": "estimate", "review": review}
        estimate = service.request(self.work, params)["estimate"]
        self.assertNotIn("review-secret", str(estimate))
        self.assertEqual(estimate["review"]["max_calls"], 14)
        start = dict(params, consent=True, version=estimate["version"], action="start")
        with patch.object(jobs, "start") as queue:
            with (
                patch.object(service.story_review, "_SMART", "权限已变更"),
                self.assertRaises(storage.Conflict),
            ):
                service.request(self.work, start)
            for changes in ({"mode": "full"}, {"model": "analysis-model"}):
                with self.assertRaises(storage.Conflict):
                    service.request(
                        self.work, dict(start, review={**review, **changes})
                    )
            with self.assertRaises(storage.Conflict):
                service.request(
                    self.work, {k: v for k, v in start.items() if k != "review"}
                )
            for changes in (
                {"api_key": "override"},
                {"mode": "bad"},
                {"profile_id": ""},
            ):
                with self.assertRaises(observer.Error):
                    service.request(
                        self.work, dict(start, review={**review, **changes})
                    )
            queue.assert_not_called()
            service.request(self.work, start)
        self.assertNotIn("review-secret", str(queue.call_args.args))
        packet = json.loads(queue.call_args.kwargs["private_input"])
        self.assertEqual(packet["analysis"]["selection"]["model"], "analysis-model")
        self.assertEqual(packet["review"]["selection"]["model"], "observer-test")

    def test_review_scope_and_credentials_are_bound_to_pending_records(self):
        profile = self.saved_selection(api_key="review-secret")
        ids = []
        story.add_drafts(self.work, [dict(FACT, chapter=2)], inserted_ids=ids)
        params = dict(profile, action="estimate", mode="smart", ids=ids)
        request = service.review_request
        plan = request(self.work, params)["estimate"]
        self.assertEqual(plan["count"], 1)
        self.assertNotIn("review-secret", str(plan))
        start = dict(params, consent=True, version=plan["version"], action="start")
        with patch.object(jobs, "start") as queue:
            for change in ({"consent": False}, {"ids": []}, {"api_key": "override"}):
                with self.assertRaises(observer.Error):
                    request(self.work, {**start, **change})
            for change in (
                {"mode": "full"},
                {"model": "observer-test"},
                {"force": True},
                {"ids": ["other"]},
                {"start": 1},
                {"end": 2},
            ):
                with self.assertRaises(storage.Conflict):
                    request(self.work, {**start, **change})
            self.saved_selection(id=profile["profile_id"], api_key="key-rotated")
            with self.assertRaises(storage.Conflict):
                request(self.work, start)
            queue.assert_not_called()

    def test_organization_has_its_own_scope_model_consent_and_job(self):
        from unittest.mock import MagicMock

        from novelkit import story_organize
        from webpanel.services import story_review_worker as worker

        profile = self.saved_selection(api_key="organize-secret")
        request = service.review_request
        params = dict(profile, action="estimate", mode="organize")
        (self.work / "3_origin.txt").write_text(SOURCE, encoding="utf-8")
        ids = []
        story.add_drafts(
            self.work, [dict(FACT, chapter=n) for n in (2, 3)], inserted_ids=ids
        )
        self.assertEqual(request(self.work, params)["estimate"]["count"], 0)
        story.update(
            self.work,
            {
                "version": story.book(self.work)["version"],
                "action": "approve",
                "ids": ids,
            },
        )
        plan = request(self.work, params)["estimate"]
        self.assertEqual(
            (plan["count"], plan["groups"], plan["mode"]), (1, 1, "organize")
        )
        self.assertNotIn("organize-secret", str(plan))
        start = dict(params, action="start", consent=True, version=plan["version"])
        with patch.object(jobs, "start") as launch:
            for change in (
                {"ids": ids},
                {"start": 1},
                {"force": True},
                {"consent": False},
            ):
                with self.assertRaises(observer.Error):
                    request(self.work, {**start, **change})
            for change in (
                {"model": "observer-test"},
                {"mode": "full"},
                {"version": ""},
            ):
                with self.assertRaises(storage.Conflict):
                    request(self.work, {**start, **change})
            with self.assertRaises(observer.Error):
                service.request(
                    self.work,
                    dict(
                        profile,
                        action="estimate",
                        review={
                            "mode": "organize",
                            "profile_id": profile["profile_id"],
                            "model": profile["model"],
                        },
                    ),
                )
            launch.assert_not_called()
            request(self.work, start)
        self.assertEqual(launch.call_args.args[0], "story-organize")
        self.assertNotIn("organize-secret", str(launch.call_args.args))
        packet = json.loads(launch.call_args.kwargs["private_input"])
        with (
            patch.object(worker.llm, "create_client", return_value=MagicMock()),
            patch.object(worker.story_review, "run") as reviewer,
            patch.object(
                story_organize,
                "run",
                return_value={"groups": 1, "merged": 1, "kept": 0},
            ) as organizer,
        ):
            worker.run(packet)
            reviewer.assert_not_called()
            organizer.assert_called_once()
            self.assertEqual(organizer.call_args.args[2], profile["model"])
            self.assertEqual(
                organizer.call_args.kwargs["version"],
                story_organize.plan(self.work)["version"],
            )

    def test_followup_failure_keeps_progress_and_only_sends_new_ids(self):
        from unittest.mock import MagicMock

        from webpanel.services import story_review_worker as worker

        ids = []
        story.add_drafts(
            self.work, [dict(FACT, chapter=2, value="兄妹")], inserted_ids=ids
        )
        profile = self.saved_selection(api_key="review-secret")
        review = {
            "mode": "smart",
            "profile_id": profile["profile_id"],
            "model": "observer-test",
        }
        params = dict(profile, action="estimate", review=review)
        estimate = service.request(self.work, params)["estimate"]
        with patch.object(jobs, "start") as queue:
            service.request(
                self.work,
                dict(params, action="start", consent=True, version=estimate["version"]),
            )
        packet = json.loads(queue.call_args.kwargs["private_input"])
        with (
            patch.object(worker.llm, "create_client", return_value=MagicMock()),
            patch.object(
                observer.story_tools, "invoke", return_value={"facts": [FACT]}
            ),
            patch.object(
                worker.story_review, "run", side_effect=observer.Error("中止")
            ) as run,
            self.assertRaises(observer.Error),
        ):
            worker.run(packet)
        self.assertFalse(observer.plan(self.work).pending)
        records = story.book(self.work)["items"]
        self.assertEqual(len(records), 2)
        self.assertEqual(
            set(run.call_args.kwargs["ids"]), {i["id"] for i in records} - set(ids)
        )
        self.assertTrue(all(i["status"] == "pending" for i in records))
        # Only the linked batch should resume. There are no extraction requests,
        # and the older draft in this very same chapter is outside the scope.
        remaining = service.request(self.work, params)["estimate"]
        self.assertEqual(remaining["calls"], 0)
        self.assertEqual(remaining["resume_drafts"], 1)
        self.assertEqual(
            remaining["review"]["max_calls"], worker.story_review.MAX_CALLS
        )
        with patch.object(jobs, "start") as queue:
            service.request(
                self.work,
                dict(
                    params, action="start", consent=True, version=remaining["version"]
                ),
            )
        key = run.call_args.kwargs["ids"][0]
        with (
            patch.object(
                worker.llm, "create_client", return_value=MagicMock()
            ) as clients,
            patch.object(
                observer.story_tools,
                "invoke",
                return_value={
                    "reviews": [
                        {
                            "id": key,
                            "decision": "approve",
                            "basis": "direct",
                            "reason": "原文确证",
                        }
                    ]
                },
            ) as calls,
        ):
            worker.run(json.loads(queue.call_args.kwargs["private_input"]))
        self.assertEqual((clients.call_count, calls.call_count), (1, 1))
        self.assertEqual(
            service.request(self.work, params)["estimate"]["resume_calls"], 0
        )
        self.assertEqual(story.book(self.work)["items"][0]["status"], "pending")

    def test_card_revisions_allow_unrelated_progress_but_protect_same_record(self):
        story.add_drafts(self.work, [dict(FACT, chapter=2)])
        first = story.book(self.work)
        card = first["items"][0]
        action = {
            "action": "approve",
            "ids": [card["id"]],
            "version": first["version"],
        }
        story.add_drafts(self.work, [dict(FACT, chapter=2, value="兄妹")])
        with self.assertRaises(storage.Conflict):
            story.update(self.work, action)
        action["expected"] = {card["id"]: card["revision"]}
        updated = story.update(self.work, action)
        self.assertEqual(updated["items"][0]["status"], "approved")
        latest = story.update(
            self.work,
            {"action": "restore", "ids": action["ids"], "version": updated["version"]},
        )
        with self.assertRaises(storage.Conflict):
            story.update(self.work, {**action, "version": latest["version"]})
        with self.assertRaises(storage.Conflict):
            story.update(self.work, {**action, "expected": {}})

    def test_incomplete_unknown_or_image_only_selection_never_falls_back(self):
        selection = self.saved_selection(
            api_key="private-key",
            capabilities={"observer-test": {"text_output": False}},
        )
        for change in (
            {"profile_id": ""},
            {"profile_id": "missing"},
            {"model": "not-in-list"},
            {"model": "observer-test"},
            {"model": None},
        ):
            with self.subTest(change=change), self.assertRaises(observer.Error):
                service.request(
                    self.work, {"action": "estimate", **selection, **change}
                )
        with self.assertRaises(storage.Conflict):
            service.request(
                self.work, {"action": "estimate", **selection, "profile_version": None}
            )

    def test_subscription_workers_use_only_the_selected_cli(self):
        for protocol in ("codex", "agy"):
            with self.subTest(protocol=protocol), patch.object(jobs, "start") as queue:
                choice = self.saved_selection(name=protocol, protocol=protocol)
                estimate = service.request(self.work, {"action": "estimate", **choice})[
                    "estimate"
                ]
                service.request(
                    self.work,
                    {
                        "action": "start",
                        "consent": True,
                        "version": estimate["version"],
                        **choice,
                    },
                )
                packet = json.loads(queue.call_args.kwargs["private_input"])
                self.assertEqual(packet["client"], {"protocol": protocol})
                self.assertEqual(packet["selection"], choice)
                self.assertEqual(config.get_model(), "observer-test")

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
        self.assertNotIn("SystemExit", job["log"])
        log = jobs._JOB_DIR / (job["id"] + ".log")
        self.assertIn("SystemExit", log.read_text(encoding="utf-8"))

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
    def test_worker_uses_the_selected_inactive_key_and_model_for_all_chapters(self):
        from test_local_api import Handler, start_server

        server, state, url = start_server("ok", reply=json.dumps({"facts": []}))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.work / "9_origin.txt").write_text("后文。", encoding="utf-8")
        selection = self.saved_selection(api_key="story-secret", base_url=url)
        before = credentials.status()
        original = Handler.do_POST
        authorized = []

        def receive(handler):
            authorized.append(
                handler.headers.get("Authorization") == "Bearer story-secret"
            )
            return original(handler)

        with patch.object(Handler, "do_POST", receive):
            estimate = service.request(self.work, {"action": "estimate", **selection})[
                "estimate"
            ]
            self.assertEqual(estimate["model"], "analysis-model")
            self.assertEqual(estimate["calls"], 2)
            self.assertEqual(state.bodies, [])
            result = self.wait_job(
                service.request(
                    self.work,
                    {
                        "action": "start",
                        "consent": True,
                        "version": estimate["version"],
                        **selection,
                    },
                )
            )
        self.assertEqual(result["state"], "done", result["log"])
        self.assertEqual(authorized, [True, True])
        self.assertEqual([b["model"] for b in state.bodies], ["analysis-model"] * 2)
        self.assertEqual(credentials.status(), before)
        self.assertEqual(config.get_model(), "observer-test")
        self.assertNotIn("story-secret", str(result))
        self.assertNotIn("story-secret", str(jobs._JOBS))
        self.assertNotIn(
            "story-secret", next((self.root / "logs").glob("*.log")).read_text()
        )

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
