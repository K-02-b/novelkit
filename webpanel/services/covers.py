"""Book cover studio. The selected steps use saved profiles independently."""

from __future__ import annotations

import hashlib
import json
import sys

from novelkit import config, cover_summary, llm, storage
from novelkit import cover_store as store

from . import credentials, jobs, profiles

Error = store.Error


def _profile(choice, *, version=None):
    try:
        active, groups = credentials._groups(credentials._read_env())
    except ValueError as exc:
        raise Error("请先检查模型配置组") from exc
    if version is not None and profiles.public(active, groups)["version"] != version:
        raise storage.Conflict("模型配置已变更，请刷新页面核对配置组后再试")
    group = next((g for g in groups if g["id"] == choice.get("profile_id")), None)
    model = choice.get("model")
    if not group or not (config.is_subscription(group["protocol"]) or group["api_key"]):
        raise Error("请先选择已配置的模型服务")
    if not model or model not in [
        *group["models"],
        group["model"] or config.default_model(group["protocol"]),
    ]:
        raise Error("请选择该配置组中已保存的模型")
    return group, group.get("capabilities", {}).get(model, {})


def _limits(cap):
    context = min(
        (cap[k] for k in ("context_length", "max_input_tokens") if cap.get(k)),
        default=None,
    )
    return {
        "context_length": context,
        "max_output_tokens": cap.get("max_output_tokens"),
    }


def _summary_scope(group):
    # A provider/URL change under the same profile ID must not transfer notes
    # to another service. Rotating the key alone should allow a retry.
    protocol = group["protocol"]
    address = llm.resolve_base_url(group["base_url"], protocol)
    return hashlib.sha256(
        json.dumps([group["id"], protocol, address]).encode()
    ).hexdigest()


def view(work, query=None, *, data=None):
    with storage.locked():
        if data is None:
            data = store.read(work)
        choice = data["settings"].get("summary", {})
        if query and "profile_id" in query:
            choice = {k: query.get(k, [""])[0] for k in ("profile_id", "model")}
        try:
            group, cap = _profile(choice)
            scope = _summary_scope(group)
        except Error:
            scope, cap = "", {}
    estimate, error = None, ""
    try:
        estimate = cover_summary.plan(
            work, **_limits(cap), profile_id=scope, model=choice.get("model", "")
        )
    except cover_summary.Error as exc:
        error = str(exc)
    source = data["source_version"]
    return {
        "ok": True,
        **{
            key: data[key]
            for key in ("settings", "summary", "brief", "version", "selected_id")
        },
        "assets": [
            {
                **{
                    key: value
                    for key, value in item.items()
                    if key not in ("format", "digest")
                },
                "url": store.asset_url(work, item["id"]),
            }
            for item in data["assets"]
        ],
        "plan": estimate,
        "plan_error": error,
        "stale": bool(source and (not estimate or estimate["version"] != source)),
    }


def asset(work, token, thumb):
    with storage.locked():
        item = store.find(store.read(work), token)
        fmt = "JPEG" if thumb else item["format"]
        return (
            store.image_bytes(work, item, thumb),
            "image/" + fmt.lower(),
            store.FORMATS[fmt],
        )


def _draft(data, body):
    if "settings" in body:
        data["settings"].update(store.settings(body["settings"]))
    for key, limit, label in (
        ("summary", 12000, "整书总结"),
        ("brief", 6000, "美术描述"),
    ):
        if key in body:
            data[key] = store.field(body[key], limit, label)
    if not data["summary"] and not data["brief"]:
        data["source_version"] = ""


def _start(work, data, body):
    if body.get("consent") is not True:
        raise Error("请确认发送内容及可能产生的模型费用")
    if not body.get("profile_version"):
        raise storage.Conflict("请先载入模型配置")
    summary = body["action"] == "summarize"
    choice = data["settings"].get("summary" if summary else "image", {})
    group, cap = _profile(choice, version=body["profile_version"])
    protocol = group["protocol"]
    task = {
        "action": body["action"],
        "work": str(work),
        "model": choice["model"],
        "client": {
            "api_key": group["api_key"],
            "protocol": protocol,
            "base_url": llm.resolve_base_url(group["base_url"], protocol),
        },
    }
    if config.is_subscription(protocol):
        task["client"] = {"protocol": protocol}
    if summary:
        if cap.get("text_input") is False or cap.get("text_output") is False:
            raise Error("总结模型需要支持文本输入和输出")
        limits = _limits(cap)
        scope = _summary_scope(group)
        try:
            estimate = cover_summary.plan(
                work, **limits, profile_id=scope, model=choice["model"]
            )
        except cover_summary.Error as exc:
            raise Error(str(exc)) from exc
        if body.get("source_version") != estimate["version"]:
            raise storage.Conflict("作品原文已变更，请重新估算整书总结")
        completed = body.get("completed", estimate["completed"])
        if type(completed) is not int or completed != estimate["completed"]:
            raise storage.Conflict("总结断点已变更，请重新确认剩余请求次数")
        task.update(
            **limits,
            source_version=estimate["version"],
            summary_scope=scope,
            completed=completed,
        )
        label, kind = "整书总结", "cover-summary"
    else:
        source = store.field(body.get("source_id", ""), 32, "底图编号")
        notes = store.field(body.get("instruction", ""), 3000, "修改要求")
        if source:
            if store.find(data, source)["kind"] == "genre":
                raise Error("同品类封面仅供风格参考，不能作为修改底图")
            if not notes:
                raise Error("请填写修改要求")
        elif not (data["brief"] or data["summary"]):
            raise Error("请先填写整书总结或美术描述")
        mode = choice["mode"]
        if protocol == "anthropic_messages":
            raise Error("该协议不支持生图，请更换配置组")
        tool = (
            config.is_subscription(protocol)
            or mode == "responses"
            or (mode == "auto" and protocol == "openai_responses")
        )
        if not tool and cap.get("image_output") is False:
            raise Error("模型不支持直接输出图片，请检查生图方式")
        refs = {a["id"] for a in data["assets"] if a["kind"] != "generated"}
        if source:
            refs.add(source)
        if config.is_subscription(protocol) and mode != "auto":
            raise Error("订阅配置组仅支持自动生图方式")
        if protocol == "agy" and len(refs) > 3:
            raise Error("agy 的参考图与修改底图合计不能超过 3 张")
        if refs and cap.get("image_input") is False:
            raise Error("该模型不支持图片输入，请更换模型或移除参考图")
        task.update(mode=mode, instruction=notes, source_id=source)
        label, kind = "修改封面" if source else "生成封面", "cover-image"
    if jobs.active_job():
        raise storage.Conflict("已有任务在运行，请结束后再试")
    task["version"] = store.save(work, data)["version"]
    return jobs.start(
        kind,
        [sys.executable, "-u", "-m", "webpanel.services.cover_worker"],
        label=f"{label} · {work.name}",
        work=work.name,
        private_input=json.dumps(task, ensure_ascii=False).encode(),
    )


def update(work, body):
    action = body.get("action")
    with storage.locked():
        data = store.checked(work, body.get("version"))
        running = jobs.active_job()
        if (
            running
            and running["work"] == work.name
            and running["kind"].startswith("cover-")
        ):
            raise storage.Conflict("正在处理本书封面，请等待任务完成或取消")
        if action in ("save", "summarize", "generate"):
            _draft(data, body)
            if action != "save":
                return _start(work, data, body)
            data = store.save(work, data)
        elif action == "upload":
            kind = body.get("kind")
            if kind not in ("genre", "content"):
                raise Error("请选择同品类封面或同内容原图")
            name = store.field(body.get("name", ""), 255, "图片名称")
            data = store.add(work, data, kind, name, store.decode(body.get("data")))
        elif action == "remove":
            data = store.remove(work, data, body.get("id"))
        elif action == "select":
            item = store.find(data, body.get("id"))
            if item["kind"] == "genre":
                raise Error("同品类封面仅供参考，不能设为正式封面")
            store.image_bytes(work, item)
            data["selected_id"] = item["id"]
            data = store.save(work, data)
        else:
            raise Error("不支持的封面操作")
    return view(work, data=data)
