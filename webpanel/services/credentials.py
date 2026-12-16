"""环境配置：读取/写入 .env 中的模型 API 配置。

安全约定
--------
* 接口**从不返回**任何密钥值，只返回"是否已配置"、长度等元信息。
* 写 .env 采用**逐行替换**：只改动目标键那一行，其它行（注释、空行、别的键）
  原样保留，避免"解析再渲染"把用户的 .env 改坏。
* 覆盖前先备份为 .env.bak；写好后把权限设回 0600。
"""

from __future__ import annotations

import datetime
import os
import re
from pathlib import Path
from typing import Any

from novelkit import storage
from novelkit import text as nktext

from . import profiles

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = _PROJECT_ROOT / ".env"

API_KEY = "API_KEY"
API_BASE_URL = "API_BASE_URL"
API_MODEL = "API_MODEL"
API_PROTOCOL = "API_PROTOCOL"

REQUIRED_KEYS: dict[str, str] = {
    API_KEY: "翻译模型 API Key",
}

# 可选项：留空就用内置默认，因此**不影响** all_set 的判定。
# 面板「模型配置」写这些键，命令行与面板读同一份 .env。
OPTIONAL_KEYS: dict[str, str] = {
    API_BASE_URL: "模型 API 地址（留空则用内置默认）",
    API_MODEL: "模型 ID（留空则用内置默认）",
    API_PROTOCOL: "模型接口协议（留空则默认 openai_chat）",
}

# 这些键的值**可以公开回显**（不是密钥）：面板要把当前设置显示出来供修改。
PLAINTEXT_KEYS = {API_BASE_URL, API_MODEL, API_PROTOCOL}


def _optional_default(key: str) -> str:
    from novelkit import config as nkconfig

    if key == API_BASE_URL:
        return nkconfig.DEFAULT_BASE_URL
    if key == API_PROTOCOL:
        return nkconfig.DEFAULT_PROTOCOL
    return nkconfig.DEFAULT_MODEL


def _read_env() -> str:
    try:
        return ENV_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _env_value(text: str, key: str) -> str:
    # 注意用 [ \t] 而不是 \s：\s 会匹配换行，导致**值为空时把下一行吞进来**
    # （`API_BASE_URL=` 后面若紧跟 `API_MODEL=`，旧正则会把 "API_MODEL=" 当成前者的值）。
    pattern = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=[ \t]*(.*)$", re.MULTILINE)
    match = pattern.search(text)
    if not match:
        return ""
    value = match.group(1).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


def _groups(text):
    current = {
        field: (os.environ.get(key, _env_value(text, key)) or "").strip()
        for field, key in (
            ("base_url", API_BASE_URL),
            ("model", API_MODEL),
            ("api_key", API_KEY),
            ("protocol", API_PROTOCOL),
        )
    }
    return profiles.read(text, current)


@storage.locked()
def status() -> dict[str, Any]:
    """只返回"有没有配置"，绝不返回值本身（可公开项除外）。"""
    text = _read_env()
    try:
        active, groups = _groups(text)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    info: dict[str, Any] = {}
    for key, description in REQUIRED_KEYS.items():
        raw = os.environ.get(key, _env_value(text, key))
        info[key] = {
            "configured": bool(raw),
            "length": len(raw),
            "description": description,
        }

    # 可选项：base_url / model 不是密钥，直接把当前值回显，方便在面板里改。
    for key, description in OPTIONAL_KEYS.items():
        raw = (os.environ.get(key, _env_value(text, key)) or "").strip()
        info[key] = {
            "configured": bool(raw),
            "length": len(raw),
            "value": raw,
            "default": _optional_default(key),
            "description": description,
            "optional": True,
        }

    env_exists = ENV_PATH.exists()
    mtime = ""
    if env_exists:
        try:
            mtime = datetime.datetime.fromtimestamp(ENV_PATH.stat().st_mtime).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        except OSError:
            pass

    return {
        "ok": True,
        "env_path": os.path.relpath(ENV_PATH, _PROJECT_ROOT),
        "env_exists": env_exists,
        "env_mtime": mtime,
        "keys": info,
        **profiles.public(active, groups),
        # 只统计**必填**项：新增的可选项（地址/模型）留空时用内置默认，
        # 不应该把"全部已配置"拖成 false。
        "all_set": all(info[key]["configured"] for key in REQUIRED_KEYS),
    }


@storage.locked()
def save(payload: dict[str, Any]) -> dict[str, Any]:
    """把凭据写入 .env。只更新显式提供的键，其余行原样保留。"""
    original = _read_env()
    if "action" in payload:
        try:
            group, comment = profiles.update(*_groups(original), payload)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return _write(
            original,
            {
                API_KEY: group["api_key"],
                API_BASE_URL: group["base_url"],
                API_MODEL: group["model"],
                API_PROTOCOL: group["protocol"],
            },
            comment,
        )
    if any(line.startswith(profiles.PREFIX) for line in original.splitlines()):
        return {"ok": False, "error": "已启用配置组，请刷新后通过配置组修改模型"}
    updates: dict[str, str] = {}

    value = payload.get(API_KEY)
    if isinstance(value, str) and value.strip():
        updates[API_KEY] = value.strip()

    # 可选项：允许**显式清空**（留空 = 回到内置默认），
    # 所以这里用 "键存在" 判断，而不是 "值非空"。
    for key in OPTIONAL_KEYS:
        if key in payload and isinstance(payload.get(key), str):
            updates[key] = payload[key].strip()

    if not updates:
        return {"ok": False, "error": "没有提供任何要保存的内容"}

    # 常见粘贴错误：把 "API_KEY=sk-xxx" 整行粘进了输入框
    api_key = updates.get(API_KEY, "")
    if api_key.startswith(f"{API_KEY}="):
        updates[API_KEY] = api_key.split("=", 1)[1].strip()

    # 必填项不能清空；可选项允许清空（表示"恢复默认"）
    stale = [
        key for key, value in updates.items() if not value and key not in OPTIONAL_KEYS
    ]
    for key in stale:
        updates.pop(key, None)
    if not updates:
        return {"ok": False, "error": "提供的值为空"}

    if any(any(c in value for c in "\r\n\x00") for value in updates.values()):
        return {"ok": False, "error": "配置项必须是单行文本"}

    # dry-run：只解析并报告会改动哪些键，绝不碰磁盘。
    # 这样测试/预览凭据解析时不会意外覆盖真实 .env。
    if payload.get("dry_run"):
        return {
            "ok": True,
            "dry_run": True,
            "would_update": sorted(updates.keys()),
            "recognized": {k: f"{len(v)} 字符" for k, v in updates.items()},
            "env_path": os.path.relpath(ENV_PATH, _PROJECT_ROOT),
        }

    # 首次保存配置组前，旧版客户端也不能把原来的密钥带到另一个服务。
    if API_KEY not in updates and (API_BASE_URL in updates or API_PROTOCOL in updates):
        _, groups = _groups(original)
        try:
            profiles.retained_key(
                groups[0],
                updates.get(API_BASE_URL, groups[0]["base_url"]),
                updates.get(API_PROTOCOL, groups[0]["protocol"]),
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    return _write(original, updates)


def _write(original, updates, comment=None):
    written: list[str] = []
    lines = original.splitlines()
    if comment:
        lines = [line for line in lines if not line.startswith(profiles.PREFIX)]
        lines.append(comment)
    for index, line in enumerate(lines):
        for key, value in updates.items():
            if re.match(rf"^[ \t]*{re.escape(key)}[ \t]*=", line):
                lines[index] = f"{key}={value}"
                written.append(key)
                break

    remaining = {k: v for k, v in updates.items() if k not in written}
    text = "\n".join(lines)
    if text and not text.endswith("\n"):
        text += "\n"
    if remaining:
        if text and not text.endswith("\n\n"):
            text += "\n"
        for key, value in remaining.items():
            text += f"{key}={value}\n"

    # 注意：Path(".env").with_suffix(".env.bak") 会得到 ".env.env.bak"，
    # 正确写法是直接接在文件名后面，与项目里已有的 .env.bak 约定一致。
    backup_path = ENV_PATH.with_name(ENV_PATH.name + ".bak")
    backup = ""
    if ENV_PATH.exists():
        nktext.write_text_atomic(str(backup_path), original, mode=0o600)
        backup = os.path.relpath(backup_path, _PROJECT_ROOT)
    nktext.write_text_atomic(str(ENV_PATH), text, mode=0o600)

    # 让面板进程内立即生效（命令行脚本每次都重新读 .env）
    for key, value in updates.items():
        os.environ[key] = value

    return {
        "ok": True,
        "updated": sorted(updates.keys()),
        "appended": sorted(remaining.keys()),
        "backup": backup,
        "env_path": os.path.relpath(ENV_PATH, _PROJECT_ROOT),
        "status": status(),
    }


def _model_catalog(client, api_key):
    # Some compatible gateways return a bare array, which OpenAI's pagination
    # decoder rejects. Read the same SDK request as JSON without a second call.
    models = client.models
    if hasattr(type(models), "with_raw_response"):
        response = models.with_raw_response.list().http_response.json()
    else:
        response = models.list()
    return profiles.catalog(response, api_key)


def verify_model_api(version=None) -> dict[str, Any]:
    """用当前配置向模型服务发一次最小请求，判断 API Key / 地址是否可用。"""
    from novelkit import config as nkconfig
    from novelkit import llm as nkllm

    with storage.locked():
        if version is not None and status().get("version") != version:
            raise storage.Conflict("配置组已切换，请刷新后再验证")
        api_key = nkconfig.get_api_key(required=False)
        if not api_key:
            return {"ok": False, "error": ".env 里还没有配置 API_KEY"}
        base_url = nkconfig.get_base_url()
        model = nkconfig.get_model()
        protocol = nkconfig.get_protocol()

    try:
        client = nkllm.create_client(
            api_key=api_key, base_url=base_url, protocol=protocol, timeout=30.0
        )
    except nkllm.DependencyError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        # 只发一个最小请求：能列出模型信息就说明地址与 Key 都能用。
        models, capabilities = _model_catalog(client, api_key)
    except Exception as exc:  # noqa: BLE001 — 网络/鉴权/额度错误都归一成一句提示
        code = getattr(exc, "status_code", None)
        if code in (404, 405):
            return {
                "ok": False,
                "unsupported": True,
                "error": "该服务未开放模型列表接口（HTTP 404/405），可直接在下方手动输入模型 ID，不影响正常保存与调用",
            }
        return {
            "ok": False,
            "error": f"调用失败：{type(exc).__name__}，请检查接口协议、地址和密钥",
        }
    finally:
        client.close()

    return {
        "ok": True,
        "message": f"模型服务可达（{model}）",
        "model": model,
        "base_url": base_url,
        "protocol": protocol,
        "models": models,
        "capabilities": capabilities,
        "capabilities_source": profiles.capability_source(protocol, base_url),
    }


def discover_models(payload: dict[str, Any]) -> dict[str, Any]:
    """按表单当前输入的协议、地址与密钥拉取可用模型列表（支持保存前自动获取）。"""
    from novelkit import llm as nkllm

    payload = payload or {}
    try:
        protocol = profiles._protocol(payload.get("protocol"))
        raw_url = profiles._url(payload.get("base_url", ""))
        secret = (
            profiles._field(payload.get("api_key", ""), 4096, "API Key")
            .removeprefix("API_KEY=")
            .strip()
        )
        if secret:
            secret = profiles._token(secret, 4096, "API Key")
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    if not secret:
        group_id = str(payload.get("id") or "").strip()
        with storage.locked():
            if payload.get("version") is not None and status().get("version") != payload.get(
                "version"
            ):
                raise storage.Conflict("配置组已更新，请刷新后再试")
            active, groups = _groups(_read_env())
            target = next((g for g in groups if g["id"] == (group_id or active)), None)
            if not target or not target.get("api_key"):
                return {"ok": False, "error": "请先填写 API Key 再获取模型列表"}
            try:
                secret = profiles.retained_key(target, raw_url, protocol)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

    effective_base = nkllm.resolve_base_url(raw_url, protocol)

    try:
        client = nkllm.create_client(
            api_key=secret, base_url=effective_base, protocol=protocol, timeout=15.0
        )
    except nkllm.DependencyError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        models, capabilities = _model_catalog(client, secret)
    except Exception as exc:  # noqa: BLE001 — 不泄露密钥或原始响应体
        code = getattr(exc, "status_code", None)
        if code in (404, 405):
            return {
                "ok": False,
                "unsupported": True,
                "error": "该服务未开放模型列表接口，可直接在下方手动输入模型 ID（不影响保存）",
            }
        return {
            "ok": False,
            "error": f"获取模型列表失败：{type(exc).__name__}，请检查接口协议、地址与 API Key",
        }
    finally:
        client.close()

    return {
        "ok": True,
        "models": models,
        "capabilities": capabilities,
        "capabilities_source": profiles.capability_source(protocol, effective_base),
        "protocol": protocol,
        "base_url": effective_base,
        "count": len(models),
    }
