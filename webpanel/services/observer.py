"""Preview a manuscript-only model job, then recheck consent and queue it."""

from novelkit import config, observer, storage

from . import jobs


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
        return {"ok": True, "estimate": observer.plan(work, **options).estimate}
    if body.get("consent") is not True:
        raise observer.Error("请确认将所选章节的中文原文发送给当前模型")
    with storage.locked():
        task = observer.plan(work, **options)
        if body.get("version") != task.estimate["version"]:
            raise storage.Conflict("作品、进度或模型配置已变化，请重新估算")
        if not task.pending:
            raise observer.Error("没有待分析的章节")
        if not config.get_api_key(required=False):
            raise observer.Error("请先在设置中配置模型 API Key")
        argv = jobs.observer_command(task, **options)
        return jobs.start(
            "observe",
            argv,
            work=work.name,
            label=f"分析剧情记忆 · {work.name} · {len(task.pending)} 章",
        )
