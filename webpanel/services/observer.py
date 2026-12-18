"""Estimate and queue chapter analysis and opt-in review with frozen model choices."""

import hashlib
import json
import math
import sys

from novelkit import config, observer, storage, story_recheck, story_review

from . import credentials, jobs

_FIELDS = ("profile_id", "model", "profile_version")


def _profile(body, purpose):
    choice = {field: body.get(field) for field in _FIELDS}
    if not choice["profile_version"]:
        raise storage.Conflict("请先载入模型配置")
    try:
        group, cap = credentials.saved_model(choice, version=choice["profile_version"])
    except ValueError as exc:
        raise observer.Error(str(exc)) from exc
    if cap.get("text_input") is False or cap.get("text_output") is False:
        raise observer.Error(f"{purpose}模型需要支持文本输入和输出")
    return {"selection": choice, "client": credentials.client_options(group)}


def _review(body):
    if body.get("mode") not in ("smart", "full"):
        raise observer.Error("请选择智能审核或全自动审核")
    return {**_profile(body, "审核"), "mode": body["mode"]}


def _confirmed(estimate, review):
    # Include both the destination and the decision policy in explicit consent.
    payload = json.dumps(
        [
            estimate["version"],
            review["mode"],
            review["selection"],
            # Organization binds its own policy in the candidate plan.
            None
            if review["mode"] == "organize"
            else story_review.policy_version(review["mode"]),
        ],
        sort_keys=True,
    )
    return {**estimate, "version": hashlib.sha256(payload.encode()).hexdigest()}


def _prepare(work, body, options):
    profile = None
    if any(field in body for field in _FIELDS):
        profile = _profile(body, "剧情分析")
    task = observer.plan(
        work,
        selection=profile and profile["selection"],
        linked="review" in body,
        **options,
    )
    budget = body.get("recheck_budget", 0)
    if budget and not profile:
        raise observer.Error("请为增量复核选择已保存的分析模型")
    story_recheck.estimate(task, budget)
    if "review" not in body:
        return task, profile, None, task.estimate

    choice = body["review"]
    if (
        not profile
        or not isinstance(choice, dict)
        or set(choice) != {"mode", "profile_id", "model"}
    ):
        raise observer.Error("请分别选择分析和审核模型")
    review = _review({**choice, "profile_version": body["profile_version"]})
    estimate = _confirmed(task.estimate, review)
    # Each source chunk contributes at most MAX_FACTS drafts. Batches do not
    # cross chapters and can only get smaller when duplicates are skipped.
    estimate["review"] = {
        "memory_chars": story_review.REVIEW_CHARS,
        "model": choice["model"],
        "mode": choice["mode"],
        "max_calls": (
            estimate["calls"] * math.ceil(observer.MAX_FACTS / story_review.BATCH_SIZE)
            + estimate["resume_calls"]
        )
        * story_review.MAX_CALLS,
    }
    return task, profile, review, estimate


def _start(work, label, review, **kwargs):
    packet = {"work": work.name, "review": review, **kwargs}
    kind = "observe" if "analysis" in packet else "story-review"
    if review and review["mode"] == "organize":
        kind = "story-organize"
    return jobs.start(
        kind,
        [sys.executable, "-u", "-m", "webpanel.services.story_review_worker"],
        work=work.name,
        label=label,
        private_input=json.dumps(packet, ensure_ascii=False).encode(),
    )


def request(work, body):
    action = body.get("action")
    if action not in ("estimate", "start"):
        raise observer.Error("请选择估算用量或开始分析")
    options = {
        "start": body.get("start"),
        "end": body.get("end"),
        "force": body.get("force", False),
    }
    if action == "estimate":
        return {"ok": True, "estimate": _prepare(work, body, options)[-1]}
    if body.get("consent") is not True:
        raise observer.Error("请确认将所选章节的中文原文和相关记忆发送给所选模型")
    with storage.locked():
        task, profile, review, estimate = _prepare(work, body, options)
        if body.get("version") != estimate["version"]:
            raise storage.Conflict("作品、进度或模型配置已变化，请重新估算")
        recheck = estimate["recheck"]
        chapters = len(task.pending.keys() | task.resume.keys())
        if not chapters and not (recheck["budget"] and recheck["pending"]):
            raise observer.Error("没有待分析的章节或已启用的复核任务")
        if profile is None and not config.model_configured():
            raise observer.Error("请先在设置中配置模型订阅或 API Key")
        if review or recheck["budget"]:
            label = "分析并审核剧情记忆" if review else "分析剧情记忆"
            if not chapters:
                label, chapters = "增量复核剧情记忆", recheck["pending"]
            return _start(
                work,
                f"{label} · {work.name} · {chapters} 章",
                review,
                analysis=profile,
                options=options,
                recheck_budget=recheck["budget"],
                version=task.estimate["version"],
            )
        argv = jobs.observer_command(task, **options)
        private_input = None
        if profile:
            argv.append("--profile-stdin")
            private_input = json.dumps(profile, ensure_ascii=False).encode()
        return jobs.start(
            "observe",
            argv,
            work=work.name,
            label=f"分析剧情记忆 · {work.name} · {len(task.pending)} 章",
            private_input=private_input,
        )


def review_request(work, body):
    action = body.get("action")
    organize = body.get("mode") == "organize"
    allowed = {*_FIELDS, "action", "consent", "version", "mode"}
    if not organize:
        allowed.update(("start", "end", "ids", "force"))
    if action not in ("estimate", "start") or set(body) - allowed:
        raise observer.Error("请选择审核范围、审核方式和已保存的模型")
    options = {
        "start": body.get("start"),
        "end": body.get("end"),
        "ids": body.get("ids"),
        "force": body.get("force", False),
    }
    if "ids" in body and not options["ids"]:
        raise observer.Error("请先选择待审核的记录")
    with storage.locked():
        if organize:
            # Separate authorization. Neither linked analysis nor a draft
            # review (even a forced one) can modify approved records.
            from novelkit import story_organize

            review = {**_profile(body, "整理"), "mode": "organize"}
            options = {}
            plan = story_organize.plan(work)
        else:
            review = _review(body)
            plan = story_review.plan(work, mode=review["mode"], **options)
        estimate = _confirmed(plan, review)
        if action == "estimate":
            return {
                "ok": True,
                "estimate": {
                    **estimate,
                    "model": review["selection"]["model"],
                    "mode": review["mode"],
                },
            }
        if body.get("consent") is not True:
            if organize:
                raise observer.Error(
                    "请确认发送已确认记忆和原文引句，并允许合并重复出处"
                )
            raise observer.Error("请确认发送草稿、原文片段和相关记忆，并允许自动审核")
        if body.get("version") != estimate["version"]:
            raise storage.Conflict("记忆、审核范围或模型配置已变化，请重新估算")
        if not plan["count"]:
            if organize:
                raise observer.Error("没有需要整理的同主题记忆")
            raise observer.Error("所选范围内没有可自动审核的记录")
        label = "全书记忆整理" if organize else "审核剧情记忆"
        return _start(
            work,
            f"{label} · {work.name} · {plan['count']} 条",
            review,
            options=options,
            version=plan["version"],
        )
