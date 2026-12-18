"""Subscription-only Antigravity CLI client using its headless NDJSON protocol."""

from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

from .subscriptions import EmptyResponse, Error, environment, executable, validate_model

_FAILED = "agy 请求未完成，请检查登录、订阅用量、模型和 CLI 版本。未切换到付费 API。"
_USAGE = "无法核实 agy 的五小时和每周订阅额度，已停止。请检查 agy usage --json。"
_LOGIN = "请在面板主机上用运行面板的系统用户执行 agy login，然后重试。"


def _settings(image):
    settings = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    try:
        saved = json.loads(settings.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        saved = {}
    except (OSError, ValueError, RecursionError):
        raise Error("请检查 agy 的 settings.json。") from None
    if not isinstance(saved, dict) or saved.get("modelProvider") or saved.get("gcp"):
        raise Error("agy 检测到其他计费配置，请切回个人订阅登录后使用。")
    deny = [
        "command(*)",
        "mcp(*)",
        "read_url(*)",
        "execute_url(*)",
        "download_url(*)",
        "write_file(*)",
    ]
    if not image:
        deny.append("read_file(*)")
    return json.dumps(
        {
            "useG1Credits": False,
            "modelProvider": "",
            "allowNonWorkspaceAccess": False,
            "agentMode": "",
            "toolPermission": "request-review",
            "permissions": {"deny": deny},
        },
        separators=(",", ":"),
    )


def _command(workspace, *args, timeout=25, message=None, image=False, failure=_FAILED):
    command = [executable("agy"), "--settings", _settings(image), *args]
    try:
        # The CLI can be verbose. Never forward diagnostics or prompts to job logs,
        # error responses, argv or the panel's environment.
        with tempfile.TemporaryFile() as output:
            proc = subprocess.run(
                command,
                input=message if message is not None else b"",
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=environment("agy"),
                cwd=workspace,
                timeout=timeout,
                check=False,
            )
            if proc.returncode or output.tell() > 16 * 1024**2:
                raise Error(failure)
            output.seek(0)
            return output.read().decode("utf-8-sig", errors="replace")
    except subprocess.TimeoutExpired:
        raise Error("agy 超时，未自动重试。请先检查订阅用量和已有产物。") from None
    except OSError:
        raise Error("无法启动 agy，请检查 CLI 安装、权限和临时目录。") from None


def _objects(output):
    for line in output.splitlines():
        try:
            value = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(value, dict):
            yield value


def _check(workspace, model):
    _command(workspace, "login", "--status", failure=_LOGIN)
    if model is None:  # Discovery must still work when a different pool is exhausted.
        return
    family = validate_model(model).lower().partition("-")[0]
    pool = {"gemini": "gemini", "claude": "3p", "gpt": "3p"}.get(family)
    if not pool or "-" not in model:
        raise Error("无法确认该模型对应的 agy 订阅额度，已停止。")
    raw = _command(workspace, "usage", "--json", failure=_USAGE)
    result = next(
        (item for item in _objects(raw) if item.get("status") == "SUCCESS"), None
    )
    try:
        # 1.5 exposes Gemini buckets. 1.6 adds a separate shared Claude/GPT
        # pool. Never borrow a missing window from another group or pool.
        expected = {f"{pool}-5h", f"{pool}-weekly"}
        found = False
        for group in result["command"]["data"]["groups"]:
            seen = set()
            for bucket in group.get("buckets", []):
                name = bucket.get("id")
                if name not in expected:
                    continue
                if name in seen or found:
                    raise Error(_USAGE)
                seen.add(name)
                disabled = bucket.get("disabled", False)
                if disabled is True and name == f"{pool}-5h":
                    continue
                if disabled is not False:
                    raise Error(_USAGE)
                left = bucket["remaining_fraction"]
                if type(left) not in (int, float) or not 0 <= left <= 1:
                    raise Error(_USAGE)
                if not left:
                    label = "Gemini" if pool == "gemini" else "Claude/GPT"
                    raise Error(f"agy {label} 订阅额度已用完，请等待刷新。不会使用额外积分。")
            if seen:
                if seen != expected:
                    raise Error(_USAGE)
                found = True
        if not found:
            raise Error(_USAGE)
    except (AttributeError, KeyError, TypeError):
        raise Error(_USAGE) from None


def _models(raw):
    # 'agy models' is a terminal table in 1.5.x. Only keep IDs, never banners,
    # account identifiers or raw command output. Also accept structured catalogs.
    seen = {}

    def add(model):
        if not isinstance(model, str):
            return
        try:
            seen[validate_model(model)] = None
        except Error:
            return

    for item in _objects(raw):
        rows = item.get("models", item.get("data", []))
        if isinstance(rows, list):
            for row in rows:
                add(row.get("id") if isinstance(row, dict) else row)
    for line in re.sub(r"\x1b\[[0-9;]*m", "", raw).splitlines():
        if line.lstrip().startswith(("{", "[")):
            continue
        # ID columns can follow a display name or a selection marker.
        for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9.:_+/-]*", line):
            if re.fullmatch(
                r"(?:gemini|claude|gpt|antigravity|ag)-[a-zA-Z0-9._+-]+",
                token,
                re.IGNORECASE,
            ):
                add(token)
                break
    if not seen:
        raise Error(
            "已登录 agy，但无法识别模型列表。请用 agy models 查看并手动填写模型 ID。"
        )
    return [{"id": m, "text_input": True, "text_output": True} for m in seen]


def catalog(*, model=None):
    with tempfile.TemporaryDirectory(prefix="novelkit-agy-") as workspace:
        _check(workspace, model)
        rows = _models(_command(workspace, "models"))
        if model is not None and not any(row["id"] == model for row in rows):
            raise Error("当前模型不在 agy 模型列表中，请检查模型 ID。")
        return rows


def run_prompt(*, model, prompt, timeout, workspace, image):
    validate_model(model)
    _check(workspace, model)
    payload = json.dumps(
        {"event": "user", "message": {"content": prompt}}, ensure_ascii=False
    )
    output = _command(
        workspace,
        "--model",
        model,
        "--disable-slash-commands",
        "--print-timeout",
        f"{max(1, math.ceil(timeout))}s",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        message=(payload + "\n").encode(),
        image=image,
        timeout=timeout + 5,
    )
    results = [
        event.get("result")
        for event in _objects(output)
        if event.get("event") == "result"
    ]
    if (
        len(results) != 1
        or not isinstance(results[0], dict)
        or results[0].get("status") != "SUCCESS"
    ):
        raise Error(_FAILED)
    return results[0]


def complete(*, model, prompt, timeout):
    with tempfile.TemporaryDirectory(prefix="novelkit-agy-") as workspace:
        result = run_prompt(
            model=model,
            prompt=prompt,
            timeout=timeout,
            workspace=Path(workspace),
            image=False,
        )
    response = result.get("response")
    if not isinstance(response, str):
        raise Error("agy 没有返回有效文本，请检查订阅用量和模型。")
    if not response.strip():
        raise EmptyResponse("agy 返回空文本。")
    return response
