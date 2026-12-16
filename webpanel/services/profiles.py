"""Named model configurations, written atomically with the active .env fields.

Only the active key is an environment variable. Inactive keys live in a
single JSON comment ignored by both dotenv readers and child environments.
The public projection is an explicit allow-list. Never log a profile.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import urlsplit

from novelkit import config, llm, storage, subscriptions

from . import model_capabilities as caps

PREFIX = "# NOVELKIT_PROFILES_V1="
_VERSION_KEY = secrets.token_bytes(32)
MAX_MODELS = caps.MAX_MODELS


def _field(value, limit, label, *, required=False):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]", value)
        or (required and not value.strip())
    ):
        raise ValueError(f"请检查{label}，最多 {limit} 字，限单行")
    return value.strip()


def _token(value, limit, label):
    value = _field(value, limit, label)
    if value and (
        any(c.isspace() for c in value) or value[0] in "\"'" or "${" in value
    ):
        raise ValueError(f"{label}不能含空白、变量或外层引号")
    return value


def _url(value):
    value = _token(value, 2048, "API 地址")
    if value:
        try:
            parsed = urlsplit(value)
            if (
                parsed.scheme not in ("https", "http")
                or not parsed.hostname
                or parsed.username is not None
                or parsed.query
                or parsed.fragment
                or "\\" in value
                or parsed.port == 0
            ):
                raise ValueError
        except ValueError as exc:
            raise ValueError(
                "请使用完整的 HTTP(S) 地址，不含凭据、查询参数或片段"
            ) from exc
    return value


def _models(values, selected):
    if not isinstance(values, list):
        raise ValueError("请检查模型列表")  # noqa: TRY004 -- panel validation error
    ids = list(dict.fromkeys(_token(v, 256, "模型 ID") for v in values if v != ""))
    ids = [v for v in ids if v]
    if selected and selected not in ids:
        ids.insert(0, selected)
    if len(ids) > MAX_MODELS:
        raise ValueError("每组最多保存 500 个模型")
    return ids


def _protocol(value):
    raw = _field(value or config.DEFAULT_PROTOCOL, 32, "接口协议").lower()
    if not raw:
        return config.DEFAULT_PROTOCOL
    if raw not in config.VALID_PROTOCOLS:
        raise ValueError("不支持的接口协议，请重新选择")
    return raw


def capability_source(protocol, base_url):
    """Stable across restarts. A changed endpoint or protocol drops stale hints."""
    endpoint = (
        ""
        if config.is_subscription(protocol)
        else llm.resolve_base_url(base_url, protocol)
    )
    return hashlib.sha256(f"{protocol}\n{endpoint}".encode()).hexdigest()


def reject_api_fields(payload):
    """A CLI subscription uses its own login, never user-supplied API credentials."""
    for name in ("api_key", "base_url", "API_KEY", "API_BASE_URL"):
        value = payload.get(name, "")
        if not isinstance(value, str) or value.strip():
            raise ValueError("订阅配置不接受 API Key 或 API 地址，请清空后重试")


def _profile(raw):
    protocol = _protocol(raw.get("protocol"))
    model = _token(raw.get("model", ""), 256, "模型 ID")
    if config.is_subscription(protocol):
        # Ignore stray environment overrides and stale fields in old records.
        key = base_url = ""
        model = model or config.default_model(protocol)
    else:
        key = _token(raw.get("api_key", ""), 4096, "API Key")
        base_url = _url(raw.get("base_url", ""))
    models = _models(raw.get("models", []), model)
    source = capability_source(protocol, base_url)
    metadata = caps.validated(raw.get("capabilities", {}), models)
    return {
        "id": _field(raw["id"], 32, "配置组编号", required=True),
        "name": _field(raw["name"], 48, "配置组名称", required=True),
        "protocol": protocol,
        "base_url": base_url,
        "model": model,
        "models": models,
        "capabilities": metadata
        if raw.get("capabilities_source", source) == source
        else {},
        "capabilities_source": source,
        "api_key": key,
    }


def read(text, current):
    lines = [
        line[len(PREFIX) :] for line in text.splitlines() if line.startswith(PREFIX)
    ]
    if not lines:
        protocol = _protocol(current.get("protocol"))
        if config.is_subscription(protocol):
            return "default", [
                _profile({"id": "default", "name": "默认配置", **current})
            ]
        return "default", [
            {
                "id": "default",
                "name": "默认配置",
                **current,
                "protocol": protocol,
                "models": [current["model"]] if current["model"] else [],
                "capabilities": {},
                "capabilities_source": capability_source(protocol, current["base_url"]),
            }
        ]
    try:
        if len(lines) != 1:
            raise ValueError
        raw = json.loads(lines[0])
        active = raw["active"]
        rows = raw["profiles"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
            raise ValueError
        groups = [
            _profile({**row, **(current if row["id"] == active else {})})
            for row in rows
        ]
        ids = {g["id"] for g in groups}
        if active not in ids or len(ids) != len(groups):
            raise ValueError
        return active, groups
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(
            "配置组记录损坏，请检查 .env 的 NOVELKIT_PROFILES_V1 行或备份"
        ) from exc


def public(active, groups):
    # A keyed, process-local revision also detects out-of-band key rotation.
    digest = hmac.digest(
        _VERSION_KEY, json.dumps([active, groups], sort_keys=True).encode(), "sha256"
    )
    return {
        "active_id": active,
        "version": digest.hex(),
        "profiles": [
            {
                "id": row["id"],
                "name": row["name"],
                "protocol": row.get("protocol") or config.DEFAULT_PROTOCOL,
                "model": row["model"],
                "base_url": row["base_url"],
                "models": row["models"],
                "capabilities": row.get("capabilities", {}),
                "capabilities_source": row.get("capabilities_source", ""),
                "configured": config.is_subscription(row["protocol"])
                or bool(row["api_key"]),
            }
            for row in groups
        ],
    }


def retained_key(previous, base_url, protocol):
    """Keep a saved key only when it will go to the same service."""
    if config.is_subscription(protocol) or config.is_subscription(previous["protocol"]):
        return ""
    old = llm.resolve_base_url(
        previous["base_url"], _protocol(previous.get("protocol"))
    )
    new = llm.resolve_base_url(base_url, _protocol(protocol))
    if previous["api_key"] and old != new:
        raise ValueError("修改 API 地址时请重新输入该服务的密钥")
    return previous["api_key"]


def update(active, groups, payload):
    if payload.get("version") != public(active, groups)["version"]:
        raise storage.Conflict("配置组已更新，请刷新后再操作")
    action = payload.get("action")
    key = _field(payload.get("id", ""), 32, "配置组编号")
    rows = {row["id"]: row for row in groups}
    previous = rows.get(key)
    if key and not previous:
        raise storage.Conflict("配置组已不存在，请刷新")
    if action == "save_profile":
        if not key:
            if len(rows) >= 50:
                raise ValueError("最多保存 50 组配置")
            key = secrets.token_hex(12)
        prior = previous or {}
        protocol = _protocol(payload.get("protocol", prior.get("protocol")))
        subscription = config.is_subscription(protocol)
        if subscription:
            reject_api_fields(payload)
        if (
            previous
            and previous["protocol"] != protocol
            and (subscription or config.is_subscription(previous["protocol"]))
        ):
            # Never inherit an HTTP key, address or model catalog across this boundary.
            prior = {}
        secret = (
            _field(payload.get("api_key", ""), 4096, "API Key")
            .removeprefix("API_KEY=")
            .strip()
        )
        group = _profile(
            {
                **prior,
                **payload,
                "id": key,
                "name": payload.get("name"),
                "api_key": secret,
            }
        )
        if subscription:
            for model in group["models"]:
                subscriptions.validate_model(model)
        if any(
            row["name"].casefold() == group["name"].casefold()
            for row in groups
            if row["id"] != key
        ):
            raise ValueError("配置组名称已存在")
        if not secret and previous and not subscription:
            group["api_key"] = retained_key(
                previous, group["base_url"], group["protocol"]
            )
        if not subscription and not group["api_key"]:
            raise ValueError("请填写本配置组的 API Key")
        rows[key] = group
        if payload.get("activate") is True:
            active = key
    elif action == "activate_profile" and previous:
        if config.is_subscription(previous["protocol"]):
            reject_api_fields(payload)
        elif not previous["api_key"]:
            raise ValueError("请先配置本组的 API Key")
        if "model" in payload:
            model = _token(payload["model"], 256, "模型 ID")
            if model != previous["model"] and model not in previous["models"]:
                raise ValueError("请选择已保存的模型")
            rows[key] = {**previous, "model": model}
        active = key
    elif action == "delete_profile" and previous:
        if key == active:
            raise ValueError("请先启用另一组配置，再删除本组")
        del rows[key]
    else:
        raise ValueError("未知的配置组操作")
    current = rows[active]
    # Avoid a second, potentially stale copy of the live credentials.
    stored = [
        {
            k: row[k]
            for k in ("id", "name", "models", "capabilities", "capabilities_source")
        }
        if k == active
        else row
        for k, row in rows.items()
    ]
    comment = PREFIX + json.dumps(
        {"active": active, "profiles": stored}, separators=(",", ":")
    )
    return current, comment


def _has_more(page):
    """Never prune against a partial catalog. Don't follow provider-supplied links."""
    keys = (
        "has_more",
        "hasMore",
        "has_next_page",
        "hasNextPage",
        "next",
        "next_page",
        "nextPage",
        "next_cursor",
        "nextCursor",
        "next_page_token",
        "nextPageToken",
        "truncated",
    )
    return any(caps.field(page, key) for key in keys)


def catalog_info(response, secret):
    """Keep only validated IDs and capabilities. Flag paging or discarded rows."""
    data = response
    truncated = False
    totals = []
    for _ in range(2):
        if isinstance(data, (list, tuple)):
            break
        if (
            caps.field(data, "error")
            or caps.field(data, "success") is False
            or caps.field(data, "ok") is False
            or caps.field(data, "status") in ("error", "failed")
        ):
            return {"models": [], "capabilities": {}, "count": 0, "truncated": True}
        for page in (
            data,
            *(caps.field(data, k) for k in ("pagination", "links", "meta", "pageInfo")),
        ):
            if not page:
                continue
            truncated |= _has_more(page)
            for field in ("total", "total_count", "totalCount"):
                total = caps.field(page, field)
                if type(total) is int:
                    totals.append(total)
        data = next(
            (
                v
                for key in ("data", "models", "list")
                if (v := caps.field(data, key)) is not None
            ),
            None,
        )
    records = {}
    if isinstance(data, (list, tuple)):
        for row in data:
            value = row if isinstance(row, str) else caps.field(row, "id")
            try:
                model = _token(value, 256, "模型 ID")
            except ValueError:
                truncated = True
                continue
            if not model or (secret and secret in model):
                truncated = True
                continue
            if model in records:
                continue
            records[model] = caps.extract(row)
            if len(records) == MAX_MODELS:
                # Some adapters stop at the same cap without returning a cursor.
                truncated = True
                break
    return {
        "models": list(records),
        "capabilities": records,
        "count": len(records),
        "truncated": truncated or max(totals, default=0) > len(records),
    }


def catalog(response, secret):
    result = catalog_info(response, secret)
    return result["models"], result["capabilities"]


def refresh_list(group, fetched, *, prune):
    """Preserve user order, manual deployments and the configured model."""
    current = group["model"] or config.default_model(group["protocol"])
    models = group["models"]
    previous = group["capabilities"]
    incoming = fetched["capabilities"]
    # Even an all-unknown capability record means the provider listed that ID.
    # Legacy or manually entered IDs without a record are never auto-removed.
    missing = previous.keys() - incoming.keys() - {current}
    added = [model for model in incoming if model not in models]
    removed = missing if prune else set()
    truncated = (
        fetched["truncated"] or len(models) - len(removed) + len(added) > MAX_MODELS
    )
    if truncated:
        removed = set()
    kept = [model for model in models if model not in removed]
    added = added[: MAX_MODELS - len(kept)]
    updated = kept + added
    metadata = previous | incoming
    capabilities = {model: metadata[model] for model in updated if model in metadata}
    changes = {"models": updated, "capabilities": capabilities}
    return changes, {
        "changed": updated != models or capabilities != previous,
        "count": fetched["count"],
        "image_info": sum(
            row["image_input"] is not None or row["image_output"] is not None
            for row in incoming.values()
        ),
        "added": len(added),
        "removed": len(removed),
        "missing": len(missing) - len(removed),
        "missing_current": current not in incoming,
        "truncated": truncated,
    }


def discovered(response, secret):
    """Keep the original ID-only interface for existing callers."""
    return catalog(response, secret)[0]
