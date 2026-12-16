"""One cover request, never a paid retry or a fallback to another provider.

The caller validates image formats/dimensions, composes the prompt and numbers
the references in the same order as the supplied (MIME type, bytes) pairs.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import re
import socket
import time
from contextlib import closing
from urllib.parse import unquote, urlsplit

import httpx

from . import config, llm, subscriptions

MAX_IMAGE = 20 * 1024 * 1024
_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_BAD_LINK = "图片下载地址不安全，仅支持 HTTPS 公网地址（443 端口）。"
_TOO_LARGE = "图像服务返回的内容过大，单张图片上限为 20 MiB。"
_NO_IMAGE = "服务未返回可用图片，请核对生图模型和接口类型。"


class Error(ValueError):
    """Messages safe to show in the panel. Never include request or response data."""


def _endpoint(base_url, protocol, mode):
    if protocol not in ("openai_chat", "openai_responses", "dashscope"):
        raise Error("此配置组的接口协议不支持生图，请改用 OpenAI 兼容接口或百炼。")
    if mode not in ("auto", "images", "chat", "responses"):
        raise Error("请选择有效的生图接口。")
    url = urlsplit(llm.resolve_base_url(base_url, protocol))
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
    ):
        raise Error("请检查生图配置组的 API 地址。")
    root = f"{url.scheme}://{url.netloc}"
    path = re.sub(
        r"/(?:images(?:/generations|/edits)?|chat/completions|responses|models)$",
        "",
        url.path.rstrip("/"),
        flags=re.IGNORECASE,
    )
    router = url.hostname in ("openrouter.ai", "www.openrouter.ai")
    if not path and router:
        path = "/api/v1"
    elif not path and url.hostname == "api.openai.com":
        path = "/v1"
    if mode == "auto":
        if protocol == "dashscope":
            # Preserve the selected API origin, including regional workspace hosts.
            path = re.sub(r"/(?:compatible-mode|api)/v1$", "", path)
            return (
                root + path + "/api/v1/services/aigc/multimodal-generation/generation",
                "dashscope",
            )
        if protocol == "openai_responses":
            mode = "responses"
        elif router:
            mode = "router"
        else:
            mode = "images"
    return root + path, mode


def _data_url(mime, data):
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def _payload(mode, model, prompt, refs):
    """Return the relative endpoint and httpx.Request body arguments."""
    if mode == "images":
        size = {"dall-e-3": "1024x1792", "dall-e-2": "1024x1024"}.get(
            model, "1024x1536"
        )
        fields = {"model": model, "prompt": prompt, "size": size}
        if not refs:
            return "/images/generations", {"json": {**fields, "n": 1}}
        field = "image[]" if len(refs) > 1 else "image"
        files = [
            (field, (f"reference-{i}.{_EXTENSIONS[mime]}", raw, mime))
            for i, (mime, raw) in enumerate(refs, 1)
        ]
        return "/images/edits", {"data": {**fields, "n": "1"}, "files": files}

    if mode == "dashscope":
        if model.startswith(("qwen-image-2.0", "qwen-image-edit")) and len(refs) > 3:
            raise Error(
                "此千问图像模型最多接收 3 张图片，修改底图也计入，请减少参考图。"
            )
        content = [{"image": _data_url(*pair)} for pair in refs] + [{"text": prompt}]
        parameters = {"n": 1}
        if not model.startswith("qwen-image-edit"):
            parameters["size"] = "1024*1536"
        return "", {
            "json": {
                "model": model,
                "input": {"messages": [{"role": "user", "content": content}]},
                "parameters": parameters,
            }
        }

    if mode == "responses":
        content = [{"type": "input_text", "text": prompt}]
        content.extend(
            {"type": "input_image", "image_url": _data_url(*pair)} for pair in refs
        )
        return "/responses", {
            "json": {
                "model": model,
                "input": [{"role": "user", "content": content}],
                "tools": [{"type": "image_generation", "size": "1024x1536"}],
                "tool_choice": {"type": "image_generation"},
                "parallel_tool_calls": False,
                "store": False,
            }
        }

    images = [
        {"type": "image_url", "image_url": {"url": _data_url(*pair)}} for pair in refs
    ]
    if mode == "router":
        payload = {"model": model, "prompt": prompt, "aspect_ratio": "2:3"}
        if images:
            payload["input_references"] = images
        return "/images", {"json": payload}
    content = [{"type": "text", "text": prompt}, *images]
    return "/chat/completions", {
        "json": {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "modalities": ["image", "text"],
        }
    }


def _read(req, limit, *, download=False):
    """Stream raw bytes with a hard cap. Do not decompress untrusted data."""
    req.headers["Accept-Encoding"] = "identity"
    timeout = 30 if download else 300
    req.extensions["timeout"] = httpx.Timeout(timeout, connect=10).as_dict()
    deadline = time.monotonic() + timeout
    # A fresh transport carries no cookies, proxies or automatic redirects.
    # Using it directly also keeps signed download URLs out of httpx INFO logs.
    with (
        httpx.HTTPTransport(trust_env=False, retries=0) as transport,
        closing(transport.handle_request(req)) as resp,
    ):
        if not 200 <= resp.status_code < 300:
            if download:
                raise Error("图片下载失败，链接可能已过期或包含重定向。")
            raise Error(
                f"图像服务请求失败（HTTP {resp.status_code}），请检查模型、接口和额度。"
            )
        if resp.headers.get("content-encoding", "identity").lower() != "identity":
            raise Error("图像服务返回压缩数据，请使用支持无压缩响应的服务。")
        if int(resp.headers.get("content-length", "0")) > limit:
            raise Error(_TOO_LARGE)
        body = bytearray()
        for chunk in resp.iter_bytes():
            if time.monotonic() > deadline:
                raise Error("读取图片超时，未自动重试。")
            if len(body) + len(chunk) > limit:
                raise Error(_TOO_LARGE)
            body.extend(chunk)
        if not body:
            raise Error(_NO_IMAGE)
        return bytes(body)


def _public(address):
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    return not (
        ip.version == 6
        and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local)
    )


def _download(value, api_key):
    # A URL returned by a model is untrusted, unlike the explicitly configured
    # generation endpoint (which may be a local gateway).
    if (
        len(value) > 8192
        or re.search(r"[\s\\\x00-\x1f]", value)
        or (len(api_key) >= 8 and api_key in unquote(value))
    ):
        raise Error(_BAD_LINK)
    url = httpx.URL(value)
    host = url.raw_host.decode("ascii")
    if (
        url.scheme != "https"
        or not host
        or url.port not in (None, 443)
        or url.userinfo
        or url.fragment
        or "%" in host
        or host.rstrip(".").endswith((".localhost", ".local", ".internal"))
        or not ("." in host or ":" in host)
    ):
        raise Error(_BAD_LINK)
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [entry[4][0] for entry in answers]
    if not addresses or not all(_public(ip) for ip in addresses):
        raise Error(_BAD_LINK)
    # Pin the checked address, while retaining the hostname for TLS verification
    # and virtual hosting. Never resolve the provider's hostname a second time.
    req = httpx.Request(
        "GET",
        url.copy_with(host=addresses[0]),
        headers={"Host": url.netloc, "Accept": "image/*"},
        extensions={"sni_hostname": host},
    )
    return _read(req, MAX_IMAGE, download=True)


def _image_field(data):
    """Read only structured image fields. Never fetch URLs found in generated prose."""
    for item in data.get("data") or []:
        if item.get("b64_json"):
            return item["b64_json"], True
        if item.get("url"):
            return item["url"], False
    output = data.get("output")
    if isinstance(output, list):
        for call in output:
            if call.get("type") == "image_generation_call" and call.get("result"):
                return call["result"], True
    envelope = output if isinstance(output, dict) else data
    for choice in envelope.get("choices") or []:
        msg = choice.get("message") or {}
        for part in (msg.get("images") or [], msg.get("content") or []):
            if not isinstance(part, list):
                continue
            for item in part:
                if not isinstance(item, dict):
                    continue
                value = item.get("image_url") or item.get("image")
                if isinstance(value, dict):
                    value = value.get("url")
                if value:
                    return value, False
    raise Error(_NO_IMAGE)


def _decode(data, api_key):
    if not isinstance(data, dict) or data.get("error"):
        raise Error(_NO_IMAGE)
    value, inline = _image_field(data)
    if not isinstance(value, str):
        raise Error(_NO_IMAGE)
    if value.startswith("data:"):
        prefix, _, value = value.partition(",")
        if not re.fullmatch("data:image/(png|jpeg|webp);base64", prefix, re.IGNORECASE):
            raise Error(_NO_IMAGE)
    elif not inline:
        return _download(value, api_key)
    if len(value) > 4 * ((MAX_IMAGE + 2) // 3):
        raise Error(_TOO_LARGE)
    image = base64.b64decode(value, validate=True)
    if len(image) > MAX_IMAGE:
        raise Error(_TOO_LARGE)
    if not image:
        raise Error(_NO_IMAGE)
    return image


def generate(
    *,
    api_key: str = "",
    base_url: str = "",
    protocol: str,
    model: str,
    prompt: str,
    references: list[tuple[str, bytes]],
    mode: str = "auto",
) -> bytes:
    """Request one image. Explicit modes: images, chat or responses."""
    if config.is_subscription(protocol):
        if mode != "auto":
            raise Error("订阅配置组仅支持自动生图方式")
        try:
            return subscriptions.generate(
                protocol=protocol, model=model, prompt=prompt, references=references
            )
        except subscriptions.Error as exc:
            raise Error(str(exc)) from exc
    if not api_key or not model or not prompt:
        raise Error("请检查生图配置组的密钥、模型和提示词。")
    try:
        endpoint, mode = _endpoint(base_url, protocol, mode)
        if any(mime not in _EXTENSIONS or not raw for mime, raw in references):
            raise Error("请使用 PNG、JPEG 或 WebP 格式的参考图。")
        suffix, body = _payload(mode, model, prompt, references)
        req = httpx.Request(
            "POST",
            endpoint + suffix,
            headers={
                "Authorization": "Bearer " + api_key,
                "Accept": "application/json",
            },
            **body,
        )
        del body
        raw = _read(req, 4 * ((MAX_IMAGE + 2) // 3) + 1024 * 1024)
        return _decode(json.loads(raw), api_key)
    except Error:
        raise
    except (TimeoutError, httpx.TimeoutException):
        message = "图像服务响应超时，未自动重试，请先核对服务端状态。"
    except (httpx.HTTPError, OSError):
        message = "图像服务连接或图片下载失败，请检查网络。未自动重试。"
    except Exception:  # noqa: BLE001 -- sanitized boundary for untrusted services
        # Provider errors can contain full prompts, authorization or signed URLs.
        message = _NO_IMAGE
    raise Error(message)
