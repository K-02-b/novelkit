"""Preview a manuscript-only model job, then recheck consent and queue it."""

import json

from novelkit import config, observer, storage

from . import credentials, jobs


def _prepare(work, body, options):
    """Bind the preview to the saved selection, keeping client secrets out of the plan."""
    fields = ("profile_id", "model", "profile_version")
    if not any(field in body for field in fields):
        # Older panel clients use the active model for both preview and start.
        return observer.plan(work, **options), None
    choice = {field: body.get(field) for field in fields}
    if not choice["profile_version"]:
        raise storage.Conflict("请先载入模型配置")
    try:
        group, cap = credentials.saved_model(choice, version=choice["profile_version"])
    except ValueError as exc:
        raise observer.Error(str(exc)) from exc
    if cap.get("text_input") is False or cap.get("text_output") is False:
        raise observer.Error("剧情分析模型需要支持文本输入和输出")
    task = observer.plan(work, selection=choice, **options)
    return task, {"selection": choice, "client": credentials.client_options(group)}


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
        task, _ = _prepare(work, body, options)
        return {"ok": True, "estimate": task.estimate}
    if body.get("consent") is not True:
        raise observer.Error("请确认将所选章节的中文原文发送给分析模型")
    with storage.locked():
        task, profile = _prepare(work, body, options)
        if body.get("version") != task.estimate["version"]:
            raise storage.Conflict("作品、进度或模型配置已变化，请重新估算")
        if not task.pending:
            raise observer.Error("没有待分析的章节")
        if profile is None and not config.model_configured():
            raise observer.Error("请先在设置中配置模型订阅或 API Key")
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
