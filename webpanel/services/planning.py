"""Bind each planner to its own saved text model and explicit cost estimate."""

from __future__ import annotations

import json
import sys
from contextlib import closing

from novelkit import (
    config,
    llm,
    planning,
    planning_agent,
    planning_history,
    planning_review,
    storage,
)

from . import jobs, observer

_LABELS = {"character": "人物全局分析", "term": "术语审定"}


def _prepare(work, profile, options, reviewer):
    if "ids" in options:
        return planning_review.plan(
            work, selection=profile["selection"], **options
        ), None
    task = planning_agent.plan(work, selection=profile["selection"], **options)
    follow_up = None
    if reviewer:
        follow_up = planning_review.link(
            task, mode=reviewer["mode"], selection=reviewer["selection"]
        )
    return task, follow_up


def request(work, body):
    action = body.get("action")
    if action == "review-history":
        return planning_history.history(work, body)
    if action == "review-undo":
        return planning_history.undo(work, body)
    if action == "batch":
        return planning_review.batch(work, body)
    review = action in ("review-estimate", "review-start")
    if not review and action not in ("estimate", "start"):
        return planning.update(work, body)
    fields = (
        ("ids", "mode", "plan_version", "resume")
        if review
        else ("targets", "audit", "force", "review")
    )
    if set(body) - {
        "action",
        "version",
        "consent",
        "kind",
        "profile_id",
        "profile_version",
        "model",
        *fields,
    }:
        raise planning.Error("请使用已保存的模型配置")
    kind = body.get("kind")
    if kind not in planning.KINDS:
        raise planning.Error("请选择翻译规划类型")
    if action in ("start", "review-start") and body.get("consent") is not True:
        raise planning.Error("请确认规划范围、材料和模型用量")
    options = (
        {key: body.get(key) for key in ("kind", *fields)}
        if review
        else {
            "kind": kind,
            "targets": body.get("targets", []),
            "force": body.get("force", False),
            "audit": body.get("audit", False),
        }
    )
    label = _LABELS[kind] + (" · 规划审核" if review else "")
    with storage.locked():
        profile = observer._profile(body, label)
        reviewer = None
        if "review" in body:
            choice = body["review"]
            if not isinstance(choice, dict) or set(choice) != {
                "mode",
                "profile_id",
                "model",
            }:
                raise planning.Error("请分别选择规划和审核模型")
            reviewer = observer._review(
                {**choice, "profile_version": body["profile_version"]}
            )
            label += "并审核"
        task, _ = _prepare(work, profile, options, reviewer)
        if action in ("estimate", "review-estimate"):
            return {"ok": True, "estimate": task.estimate}
        if body.get("version") != task.estimate["version"]:
            raise storage.Conflict("作品、规划范围、进度或模型已变化，请重新估算")
        if not task.pending:
            raise planning.Error(
                "当前没有可审核的规划" if review else "当前没有待规划的对象"
            )
        packet = {
            "work": work.name,
            "profile": profile,
            "review": reviewer,
            "options": options,
            "version": task.estimate["version"],
        }
        return jobs.start(
            ("plan-review-" if review else "plan-") + kind,
            [sys.executable, "-u", "-m", "webpanel.services.planning"],
            work=work.name,
            label=f"{label} · {work.name} · {len(task.pending)} 项",
            private_input=json.dumps(packet, ensure_ascii=False).encode(),
        )


def run(packet):
    work = config.resolve_work_dir(packet["work"])
    profile = packet["profile"]
    reviewer = packet.get("review")
    task, follow_up = _prepare(work, profile, packet["options"], reviewer)
    if task.estimate["version"] != packet["version"]:
        raise storage.Conflict("规划输入已变化，请重新估算")
    with closing(llm.create_client(**profile["client"])) as client:
        if isinstance(task, planning_review.Review):
            planning_review.run(task, client)
            return
        added = planning_agent.run(
            task, client, on_insert=follow_up.enqueue if follow_up else None
        )
    print(f"{_LABELS[task.kind]}完成，新增 {added} 条规划。", flush=True)
    if not follow_up:
        return
    review = follow_up.prepare(task)
    if not review:
        print("没有需要审核的新增规划。")
        return
    if review.skipped:
        print(f"有 {len(review.skipped)} 条规划需要人工核对，已跳过。", flush=True)
    if not review.pending:
        # Finalize skip reasons in the manifest without contacting the provider.
        planning_review.run(review, None)
        return
    with closing(llm.create_client(**reviewer["client"])) as client:
        planning_review.run(review, client)


def main():
    try:
        run(json.load(sys.stdin.buffer))
        return 0
    except (planning.Error, storage.Conflict) as exc:
        print(f"规划中止，{exc}")
    except Exception as exc:  # noqa: BLE001 - provider errors may contain credentials
        print(f"规划中止（{type(exc).__name__}），请检查模型配置和原文")
    print("已完成的批次保留，可重新估算后继续。未完成的审核可在审核记录中继续。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
