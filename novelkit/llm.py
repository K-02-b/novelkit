"""LLM 调用层：客户端构建、指数退避重试、健壮的 JSON 抽取。

旧版的两个真实故障（都能在 log/ 与 nohup.out 里找到）：
  * `[!] 解析失败: AI 返回内容无法解析 JSON：嗯，用户提交了一段中文小说...`
    —— 模型把思考过程当成正文返回，旧代码用贪婪正则 `\\{.*\\}` 去抠 JSON 失败后直接抛错，
       整批任务被 `break` 中断。
  * `Connection error.` —— 没有任何重试，一次网络抖动就丢一章。

本模块对应地提供：
  * ResponseParseError（可重试）：解析失败时自动重试而不是直接判死；
  * 平衡括号扫描 + 尾逗号修复 + 纯文本兜底(salvage)；
  * 统一的重试策略（连接错误 / 超时 / 429 / 5xx / 解析失败）。
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import sys
import time
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

from . import config, prompt

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

_RETRYABLE_NAMES = {
    "APIConnectionError",
    "APITimeoutError",
    "RateLimitError",
    "InternalServerError",
    "ConflictError",
}

_RETRYABLE_KEYWORDS = (
    "connection",
    "timed out",
    "timeout",
    "rate limit",
    "rate_limit",
    "temporarily",
    "overloaded",
    "try again",
    "server error",
    "bad gateway",
    "service unavailable",
    "gateway time-out",
    "reset by peer",
    "eof occurred",
    "429",
    "500",
    "502",
    "503",
    "504",
)


class NovelKitError(RuntimeError):
    """本工具链所有可预期错误的基类。"""


class ResponseParseError(NovelKitError):
    """模型返回内容无法解析为约定的 JSON —— 可重试。"""

    def __init__(self, message: str, raw: str = "", reasoning: str = ""):
        super().__init__(message)
        self.raw = raw
        self.reasoning = reasoning


class DependencyError(NovelKitError):
    """缺少第三方依赖。"""


class ProtocolHTTPError(NovelKitError):
    """非 OpenAI SDK 协议（Responses / Anthropic）的 HTTP 响应异常。"""

    def __init__(self, status_code: int, message: str):
        super().__init__(f"HTTP {status_code}: {message}")
        self.status_code = status_code


def normalize_protocol(protocol: Optional[str] = None) -> str:
    raw = (protocol or config.get_protocol() or config.DEFAULT_PROTOCOL).strip().lower()
    if raw in config.VALID_PROTOCOLS:
        return raw
    raise ValueError(f"不支持的模型接口协议: {protocol}")


def resolve_base_url(base_url: Optional[str], protocol: str = "openai_chat") -> str:
    """按协议规范化 Base URL（支持阿里云 DashScope 自动转到 /compatible-mode/v1）。"""
    proto = normalize_protocol(protocol)
    if config.is_subscription(proto):
        return ""
    raw = (base_url or "").strip() or config.default_base_url(proto)
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlsplit(raw)
    path = parsed.path.rstrip("/")
    low_path = path.lower()

    if proto == "dashscope":
        for suffix in ("/chat/completions", "/models", "/responses"):
            if low_path.endswith(suffix):
                path = path[: -len(suffix)]
                low_path = path.lower()
        if not low_path or low_path == "/api/v1" or low_path.startswith("/api/v1/"):
            path = "/compatible-mode/v1"
        elif low_path == "/compatible-mode":
            path = "/compatible-mode/v1"
    elif proto == "openai_chat":
        for suffix in ("/chat/completions", "/models"):
            if low_path.endswith(suffix):
                path = path[: -len(suffix)]
                low_path = path.lower()
    elif proto == "openai_responses":
        for suffix in ("/responses", "/models"):
            if low_path.endswith(suffix):
                path = path[: -len(suffix)]
                low_path = path.lower()
    elif proto == "anthropic_messages":
        for suffix in ("/messages", "/models"):
            if low_path.endswith(suffix):
                path = path[: -len(suffix)]
                low_path = path.lower()
        if not low_path:
            path = "/v1"

    return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")).rstrip("/")


def endpoint_preview(base_url: Optional[str], protocol: str = "openai_chat") -> Dict[str, str]:
    proto = normalize_protocol(protocol)
    effective = resolve_base_url(base_url, proto)
    if config.is_subscription(proto):
        return {"protocol": proto, "base_url": "", "chat_url": "", "models_url": ""}
    if proto == "openai_responses":
        return {
            "protocol": proto,
            "base_url": effective,
            "chat_url": f"{effective}/responses",
            "models_url": f"{effective}/models",
        }
    if proto == "anthropic_messages":
        return {
            "protocol": proto,
            "base_url": effective,
            "chat_url": f"{effective}/messages",
            "models_url": f"{effective}/models",
        }
    return {
        "protocol": proto,
        "base_url": effective,
        "chat_url": f"{effective}/chat/completions",
        "models_url": f"{effective}/models",
    }


def _build_usage(prompt_tokens: int = 0, completion_tokens: int = 0, total_tokens: int = 0):
    total = total_tokens or (prompt_tokens + completion_tokens)
    return SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total,
    )


def _build_chat_response(
    content: str,
    *,
    reasoning: str = "",
    finish_reason: str = "stop",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
):
    message = SimpleNamespace(content=content, reasoning_content=reasoning or None)
    choice = SimpleNamespace(message=message, finish_reason=finish_reason)
    return SimpleNamespace(
        choices=[choice],
        usage=_build_usage(prompt_tokens, completion_tokens, total_tokens),
    )


def _responses_payload(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    messages = kwargs.get("messages") or []
    instructions = []
    inputs = []
    for msg in messages:
        role = str(msg.get("role") or "user")
        content = msg.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if role == "system":
            instructions.append(text)
        else:
            inputs.append({"role": role, "content": text})
    payload: Dict[str, Any] = {
        "model": kwargs["model"],
        "input": inputs if inputs else "",
    }
    if instructions:
        payload["instructions"] = "\n\n".join(instructions)
    if kwargs.get("temperature") is not None:
        payload["temperature"] = kwargs["temperature"]
    if kwargs.get("top_p") is not None:
        payload["top_p"] = kwargs["top_p"]
    if kwargs.get("max_tokens") is not None:
        payload["max_output_tokens"] = kwargs["max_tokens"]
    rf = kwargs.get("response_format")
    if isinstance(rf, dict) and rf.get("type") == "json_object":
        payload["text"] = {"format": {"type": "json_object"}}
    return payload


def _parse_responses_body(data: Dict[str, Any]):
    text_parts = []
    reasoning_parts = []
    details = data.get("incomplete_details")
    reason = details.get("reason") if isinstance(details, dict) else None
    finish = "stop"
    if reason == "content_filter":
        finish = "content_filter"
    elif data.get("error") or data.get("status") in ("failed", "cancelled"):
        finish = "error"
    elif details or data.get("status") == "incomplete":
        finish = "length" if reason == "max_output_tokens" else "incomplete"
    elif data.get("status") in ("queued", "in_progress"):
        finish = "incomplete"
    # A refusal can accompany the convenience output_text property.
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "reasoning":
            for s in item.get("summary") or []:
                if isinstance(s, dict) and s.get("text"):
                    reasoning_parts.append(str(s["text"]))
        for block in item.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "refusal":
                finish = "refusal"
            elif block.get("type") in ("output_text", "text") and block.get("text"):
                text_parts.append(str(block["text"]))
    if isinstance(data.get("output_text"), str) and data["output_text"]:
        text_parts = [data["output_text"]]
    usage = data.get("usage") or {}
    return _build_chat_response(
        "".join(text_parts),
        reasoning="\n".join(reasoning_parts),
        finish_reason=finish,
        prompt_tokens=int(usage.get("input_tokens") or 0),
        completion_tokens=int(usage.get("output_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or 0),
    )


def _anthropic_payload(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    messages = kwargs.get("messages") or []
    systems = []
    conv = []
    for msg in messages:
        role = str(msg.get("role") or "user")
        content = msg.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if role == "system":
            systems.append(text)
        else:
            conv.append({"role": "assistant" if role == "assistant" else "user", "content": text})
    payload: Dict[str, Any] = {
        "model": kwargs["model"],
        "max_tokens": int(kwargs.get("max_tokens") or 8192),
        "messages": conv or [{"role": "user", "content": ""}],
    }
    if systems:
        payload["system"] = "\n\n".join(systems)
    if kwargs.get("temperature") is not None:
        payload["temperature"] = kwargs["temperature"]
    if kwargs.get("top_p") is not None:
        payload["top_p"] = kwargs["top_p"]
    return payload


def _parse_anthropic_body(data: Dict[str, Any]):
    text_parts = []
    reasoning_parts = []
    for block in data.get("content") or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text" and block.get("text"):
            text_parts.append(str(block["text"]))
        elif btype == "thinking" and block.get("thinking"):
            reasoning_parts.append(str(block["thinking"]))
    usage = data.get("usage") or {}
    stop_reason = data.get("stop_reason") or "stop"
    finish = "stop"
    if data.get("error"):
        finish = "error"
    elif stop_reason == "max_tokens":
        finish = "length"
    elif stop_reason in ("refusal", "content_filter"):
        finish = stop_reason
    elif stop_reason == "model_context_window_exceeded":
        finish = "context_length_exceeded"
    elif stop_reason not in ("stop", "end_turn", "stop_sequence"):
        finish = "incomplete"
    return _build_chat_response(
        "".join(text_parts),
        reasoning="\n".join(reasoning_parts),
        finish_reason=finish,
        prompt_tokens=int(usage.get("input_tokens") or 0),
        completion_tokens=int(usage.get("output_tokens") or 0),
    )


def _raise_for_http(resp) -> None:
    if resp.status_code < 400:
        return
    try:
        body = resp.json()
        err = body.get("error")
        msg = err.get("message") if isinstance(err, dict) else str(err or body)
    except Exception:
        msg = (resp.text or "")[:300]
    raise ProtocolHTTPError(resp.status_code, str(msg or resp.reason_phrase or "Request failed"))


class _ProtocolSyncClient:
    """Sync adapter implementing OpenAI-compatible .chat.completions.create / .models.list / .close."""

    def __init__(self, protocol: str, api_key: str, base_url: str, timeout: float):
        import httpx

        self.protocol = protocol
        self.base_url = resolve_base_url(base_url, protocol)
        headers = (
            {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            if protocol == "anthropic_messages"
            else {
                "Authorization": f"Bearer {api_key}",
                "content-type": "application/json",
            }
        )
        self._http = httpx.Client(timeout=timeout, headers=headers)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create_chat))
        self.models = SimpleNamespace(list=self._list_models)

    def _create_chat(self, **kwargs):
        if self.protocol == "anthropic_messages":
            resp = self._http.post(f"{self.base_url}/messages", json=_anthropic_payload(kwargs))
            _raise_for_http(resp)
            return _parse_anthropic_body(resp.json())
        resp = self._http.post(f"{self.base_url}/responses", json=_responses_payload(kwargs))
        _raise_for_http(resp)
        return _parse_responses_body(resp.json())

    def _list_models(self):
        resp = self._http.get(f"{self.base_url}/models")
        _raise_for_http(resp)
        return resp.json()

    def close(self):
        self._http.close()


class _ProtocolAsyncClient:
    """Async adapter implementing OpenAI-compatible .chat.completions.create / .models.list / .close."""

    def __init__(self, protocol: str, api_key: str, base_url: str, timeout: float):
        import httpx

        self.protocol = protocol
        self.base_url = resolve_base_url(base_url, protocol)
        headers = (
            {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            if protocol == "anthropic_messages"
            else {
                "Authorization": f"Bearer {api_key}",
                "content-type": "application/json",
            }
        )
        self._http = httpx.AsyncClient(timeout=timeout, headers=headers)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create_chat))
        self.models = SimpleNamespace(list=self._list_models)

    async def _create_chat(self, **kwargs):
        if self.protocol == "anthropic_messages":
            resp = await self._http.post(
                f"{self.base_url}/messages", json=_anthropic_payload(kwargs)
            )
            _raise_for_http(resp)
            return _parse_anthropic_body(resp.json())
        resp = await self._http.post(
            f"{self.base_url}/responses", json=_responses_payload(kwargs)
        )
        _raise_for_http(resp)
        return _parse_responses_body(resp.json())

    async def _list_models(self):
        resp = await self._http.get(f"{self.base_url}/models")
        _raise_for_http(resp)
        return resp.json()

    async def close(self):
        await self._http.aclose()


# --------------------------------------------------------------------------
# 客户端
# --------------------------------------------------------------------------

def _import_openai():
    try:
        import openai  # type: ignore
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise DependencyError(
            "缺少 openai 依赖，请先安装：\n    pip install -r requirements.txt"
        ) from exc
    return openai


def translation_inputs(args):
    """Read the optional one-job note and client profile from the same private pipe."""
    packet = None
    feedback = ""
    if getattr(args, "feedback_stdin", False):
        try:
            packet = json.load(sys.stdin.buffer)
            feedback = prompt.task_feedback(packet["feedback"])
        except (ValueError, KeyError, TypeError):
            raise ValueError("本次意见读取失败，请重新提交") from None
    return translation_options(args, packet=packet), feedback


def translation_options(args, *, packet=None):
    """Resolve one frozen client and model for all stages of a translation."""
    if not getattr(args, "profile_stdin", False):
        return {"api_key": args.api_key, "base_url": args.base_url, "timeout": args.timeout}
    try:
        profile = packet if packet is not None else json.load(sys.stdin.buffer)
        client = profile["client"]
        protocol = client["protocol"]
        model = profile["selection"]["model"]
        if protocol not in config.VALID_PROTOCOLS or not isinstance(model, str) or not model:
            raise ValueError
        if config.is_subscription(protocol):
            options = {"protocol": protocol}
        else:
            # A partial packet must never fall through to the active key or URL.
            if not client["api_key"] or not client["base_url"]:
                raise ValueError
            options = {"protocol": protocol, "api_key": client["api_key"], "base_url": client["base_url"]}
    except (ValueError, KeyError, TypeError):
        raise ValueError("翻译模型配置不完整，请刷新后重试") from None
    args.model = model
    return {**options, "timeout": args.timeout}


def translation_error(exc, options, limit=200, *, private=False):
    """Providers can echo API keys or arbitrary fragments of a one-job note."""
    if private:
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            return f"模型请求失败（HTTP {status}）"
        if isinstance(exc, ResponseParseError):
            return "模型回复未通过格式或内容校验"
        return f"模型请求失败（{type(exc).__name__}）"
    message = str(exc)
    key = options.get("api_key")
    if key:
        message = message.replace(key, "***")
    lines = message.splitlines()
    return lines[0][:limit] if lines and lines[0] else type(exc).__name__


def create_client(
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    *,
    protocol: Optional[str] = None,
    timeout: float = 300.0,
    max_retries: int = 0,
):
    """同步客户端。

    注意 timeout 必须显式设置：旧版未设置超时，一次挂起的请求会让整个
    nohup 后台任务永久卡死；max_retries 交给本模块自己的退避逻辑，
    因此这里固定为 0，避免两层重试互相叠加。
    """
    proto = normalize_protocol(protocol)
    if config.is_subscription(proto):
        from .subscriptions import Client

        return Client(proto, timeout=timeout)
    key = api_key or config.get_api_key()
    if base_url is None:
        base_url = config.get_base_url(config.default_base_url(proto))
    effective_url = resolve_base_url(base_url, proto)
    if proto in ("openai_responses", "anthropic_messages"):
        return _ProtocolSyncClient(proto, key, effective_url, timeout=timeout)
    openai = _import_openai()
    return openai.OpenAI(
        api_key=key,
        base_url=effective_url,
        timeout=timeout,
        max_retries=max_retries,
    )


def create_async_client(
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    *,
    protocol: Optional[str] = None,
    timeout: float = 300.0,
    max_retries: int = 0,
):
    proto = normalize_protocol(protocol)
    if config.is_subscription(proto):
        from .subscriptions import AsyncClient

        return AsyncClient(proto, timeout=timeout)
    key = api_key or config.get_api_key()
    if base_url is None:
        base_url = config.get_base_url(config.default_base_url(proto))
    effective_url = resolve_base_url(base_url, proto)
    if proto in ("openai_responses", "anthropic_messages"):
        return _ProtocolAsyncClient(proto, key, effective_url, timeout=timeout)
    openai = _import_openai()
    return openai.AsyncOpenAI(
        api_key=key,
        base_url=effective_url,
        timeout=timeout,
        max_retries=max_retries,
    )


# --------------------------------------------------------------------------
# 重试
# --------------------------------------------------------------------------

def is_retryable(exc: BaseException) -> bool:
    """判断异常是否值得重试。"""
    if isinstance(exc, (ResponseParseError, asyncio.TimeoutError, TimeoutError, ConnectionError)):
        return True

    status = getattr(exc, "status_code", None) or getattr(exc, "http_status", None)
    if status is not None:
        try:
            return int(status) in RETRYABLE_STATUS
        except (TypeError, ValueError):
            pass

    name = type(exc).__name__
    if name in _RETRYABLE_NAMES:
        return True
    # 认证/参数类错误重试没有意义
    if name in {"AuthenticationError", "PermissionDeniedError", "BadRequestError", "NotFoundError"}:
        return False

    message = str(exc).lower()
    return any(keyword in message for keyword in _RETRYABLE_KEYWORDS)


def _backoff_delay(attempt: int, base_delay: float, max_delay: float) -> float:
    """指数退避 + 抖动，避免多任务同时重试造成惊群。"""
    delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
    return delay * (0.7 + random.random() * 0.6)


def call_chat(
    client,
    *,
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
    **kwargs,
):
    """带退避重试的同步 chat.completions.create。"""
    last_exc: Optional[BaseException] = None
    for attempt in range(1, retries + 2):
        try:
            return client.chat.completions.create(**kwargs)
        except BaseException as exc:  # noqa: BLE001 - 需要按类型分流
            last_exc = exc
            if attempt > retries or not is_retryable(exc):
                raise
            delay = _backoff_delay(attempt, base_delay, max_delay)
            if on_retry:
                on_retry(attempt, exc, delay)
            time.sleep(delay)
    raise last_exc  # pragma: no cover - 逻辑上不可达


def ask_terms(
    client,
    *,
    model: str,
    system: str,
    user: str,
    temperature: float = 0.2,
    extra_body: Optional[Dict[str, Any]] = None,
    retries: int = 0,
) -> str:
    """RAG 关键词提名用的一次性请求：返回模型回复原文。

    提示词与结果校验在 novelkit.rag（build_proposal_messages / parse_proposals），
    这里只负责发请求，保证各脚本用的是同一套参数形态。
    """
    params: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }
    if extra_body:
        params["extra_body"] = extra_body
    response = call_chat(client, retries=retries, **params)
    return checked_message(response).content or ""


async def acall_chat(
    client,
    *,
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
    **kwargs,
):
    """带退避重试的异步 chat.completions.create。"""
    last_exc: Optional[BaseException] = None
    for attempt in range(1, retries + 2):
        try:
            return await client.chat.completions.create(**kwargs)
        except BaseException as exc:  # noqa: BLE001
            last_exc = exc
            if attempt > retries or not is_retryable(exc):
                raise
            delay = _backoff_delay(attempt, base_delay, max_delay)
            if on_retry:
                on_retry(attempt, exc, delay)
            await asyncio.sleep(delay)
    raise last_exc  # pragma: no cover


def is_param_error(exc: BaseException) -> bool:
    """判断异常是否属于"这组请求参数模型不支持"。

    日志里同一套脚本跑过 qwen3-max / deepseek-r1 / deepseek-v3.2，
    它们对 response_format、enable_thinking、thinking_budget 的支持并不一致。
    命中这类错误时应当换一组精简参数重试，而不是直接失败。

    注意：必须先把鉴权/权限类错误排除掉。OpenAI 的错误体类型统一是
    "invalid_request_error"，如果拿它当特征，401 也会被误判成参数问题，
    于是白白把 6 组参数各试一遍。
    """
    status = getattr(exc, "status_code", None)
    try:
        status_int = int(status) if status is not None else None
    except (TypeError, ValueError):
        status_int = None

    name = type(exc).__name__
    if name in {"AuthenticationError", "PermissionDeniedError"}:
        return False
    if status_int in {401, 403}:
        return False

    if name in {"BadRequestError", "UnprocessableEntityError", "InvalidRequestError"}:
        return True
    if status_int in {400, 404, 415, 422}:
        return True

    message = str(exc).lower()
    hints = (
        "response_format",
        "enable_thinking",
        "thinking_budget",
        "repetition_penalty",
        "unsupported",
        "not supported",
        "invalid parameter",
        "unrecognized",
        "unknown parameter",
        "does not support",
    )
    return any(hint in message for hint in hints)


def param_error_hint(exc: BaseException) -> set:
    """从报错信息里推断"到底是哪个参数不被支持"。

    有了这个提示，参数降级可以一步到位（直接挑掉罪魁祸首的参数组），
    而不用从"完整参数"逐个往下试。
    """
    message = str(exc).lower()
    offenders = set()
    if "response_format" in message or "json_object" in message:
        offenders.add("response_format")
    if any(k in message for k in ("enable_thinking", "thinking_budget", "extra_body", "repetition_penalty")):
        offenders.add("extra_body")
    if "presence_penalty" in message:
        offenders.add("presence_penalty")
    if "temperature" in message:
        offenders.add("temperature")
    if "top_p" in message:
        offenders.add("top_p")
    return offenders


def run_with_retry(
    func: Callable[[], Any],
    *,
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
) -> Any:
    """通用重试包装：把"网络抖动"和"模型没吐合法 JSON"放在同一个退避循环里。

    这样一次解析失败会重新请求，而不是像旧版那样直接终止整批任务。
    """
    last_exc: Optional[BaseException] = None
    for attempt in range(1, retries + 2):
        try:
            return func()
        except BaseException as exc:  # noqa: BLE001
            last_exc = exc
            if attempt > retries or not is_retryable(exc):
                raise
            delay = _backoff_delay(attempt, base_delay, max_delay)
            if on_retry:
                on_retry(attempt, exc, delay)
            time.sleep(delay)
    raise last_exc  # pragma: no cover


async def arun_with_retry(
    func: Callable[[], Any],
    *,
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
) -> Any:
    last_exc: Optional[BaseException] = None
    for attempt in range(1, retries + 2):
        try:
            return await func()
        except BaseException as exc:  # noqa: BLE001
            last_exc = exc
            if attempt > retries or not is_retryable(exc):
                raise
            delay = _backoff_delay(attempt, base_delay, max_delay)
            if on_retry:
                on_retry(attempt, exc, delay)
            await asyncio.sleep(delay)
    raise last_exc  # pragma: no cover


# --------------------------------------------------------------------------
# JSON 抽取
# --------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _balanced_objects(text: str) -> Iterable[str]:
    """扫描出所有"顶层"平衡的 {...} 片段（正确处理字符串与转义）。"""
    depth = 0
    start = -1
    in_string = False
    escaped = False

    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start >= 0:
                    yield text[start : index + 1]
                    start = -1


def _try_loads(candidate: str) -> Optional[Any]:
    if not candidate:
        return None
    variants = (
        candidate,
        candidate.strip(),
        _TRAILING_COMMA_RE.sub(r"\1", candidate),
        _TRAILING_COMMA_RE.sub(r"\1", candidate).strip(),
    )
    for variant in variants:
        try:
            return json.loads(variant, strict=False)
        except (json.JSONDecodeError, ValueError):
            continue
    return None


def extract_json(text: str) -> Any:
    """尽最大努力从模型输出中抽出 JSON 对象。

    依次尝试：整体解析 → 去 ``` 围栏 → 平衡括号扫描 → 贪婪正则兜底。
    """
    if not text or not text.strip():
        raise ResponseParseError("模型返回内容为空")

    cleaned = text.strip()
    candidates = [cleaned]
    candidates.extend(match.group(1) for match in _FENCE_RE.finditer(cleaned))
    candidates.extend(_balanced_objects(cleaned))
    greedy = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if greedy:
        candidates.append(greedy.group(0))

    for candidate in candidates:
        parsed = _try_loads(candidate)
        if isinstance(parsed, (dict, list)):
            return parsed

    raise ResponseParseError("模型返回内容无法解析为 JSON", raw=text)


# --------------------------------------------------------------------------
# 输出规范化
# --------------------------------------------------------------------------

_CONTENT_KEYS = (
    "translated_content",
    "translation",
    "translated_text",
    "translate_content",
    "译文",
    "英文正文",
)

_FIXED_KEYS = ("new_fixed_terms", "fixed_terms", "new_terms")
_CONTEXT_KEYS = ("new_contextual_terms", "contextual_terms")
_AESTHETIC_KEYS = ("new_aesthetic_sentences", "aesthetic_sentences")
_CULTURE_KEYS = ("new_cultural_nuances", "cultural_nuances")


def _pick(data: Dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return None


def _as_str_map(value: Any) -> Dict[str, str]:
    """把任意值收敛为 {str: str}，丢弃结构性错误的数据。"""
    result: Dict[str, str] = {}
    if not isinstance(value, dict):
        return result
    for key, item in value.items():
        if isinstance(item, str) and item.strip():
            result[str(key)] = item.strip()
        elif isinstance(item, (list, tuple)):
            parts = [str(x).strip() for x in item if isinstance(x, str) and x.strip()]
            if parts:
                result[str(key)] = "; ".join(parts)
    return result


def _as_context_map(value: Any) -> Dict[str, Dict[str, str]]:
    """contextual_terms 允许两种形态：{term: {ctx: trans}} 或 {term: trans}。"""
    result: Dict[str, Dict[str, str]] = {}
    if not isinstance(value, dict):
        return result
    for key, item in value.items():
        if isinstance(item, dict):
            inner = {
                str(ctx): trans.strip()
                for ctx, trans in item.items()
                if isinstance(trans, str) and trans.strip()
            }
            if inner:
                result[str(key)] = inner
        elif isinstance(item, str) and item.strip():
            result[str(key)] = {"default": item.strip()}
    return result


def checked_message(response):
    """Never publish interrupted or explicitly refused completions."""
    if not getattr(response, "choices", None) or getattr(response, "error", None):
        raise ResponseParseError("模型未返回候选结果")
    choice = response.choices[0]
    reason = getattr(choice, "finish_reason", None)
    if (not getattr(choice, "message", None) or reason not in (None, "stop")
            or getattr(choice.message, "refusal", None)):
        raise ResponseParseError(f"模型输出不完整或被拒绝（{reason}），未写入")
    return choice.message


def validate_translation(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ResponseParseError("缺少非空译文字段")
    if re.match(r"^(?:error:|no translation available|translation failed|"
                r"(?:i(?:'m| am) sorry[,.\s]+)?i (?:cannot|can't|can’t|am unable to) (?:translate|assist|comply|provide|fulfill|process))",
                value.strip(), re.I):
        raise ResponseParseError("模型返回错误或拒绝信息，未写入")
    return value.strip()


def coerce_translation_payload(data: Any, *, paragraphs: Optional[int] = None) -> Dict[str, Any]:
    """把模型返回的 JSON 规范化成统一结构。

    这一步消除了旧版最脆弱的地方：只要模型把 new_contextual_terms 写成
    {term: "译文"}，旧代码的 `merged[...].update(v)` 就会抛
    'str' object does not support item assignment 并中断整批任务。
    """
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise ResponseParseError(f"模型返回的不是 JSON 对象，而是 {type(data).__name__}")

    terms = coerce_term_payload(data)
    content = _pick(data, _CONTENT_KEYS)
    if isinstance(content, list):
        if not content or (paragraphs is not None and len(content) != paragraphs):
            raise ResponseParseError(f"英文段落数与原文不符（收到 {len(content)} 段，要求 {paragraphs} 段）")
        lines = [validate_translation(line) for line in content]
        if any(len(line.splitlines()) != 1 for line in lines):
            raise ResponseParseError("正文数组中每项只能包含一段英文")
        content = "\n".join(lines)
    return {"translated_content": validate_translation(content), **terms}


def coerce_row_payload(data, wanted):
    """Require one usable translation for each authorized row, in any order."""
    rows = data.get("translations") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ResponseParseError("返回结果缺少 translations 数组")
    try:
        numbers = [int(str(item["row"])) for item in rows]
        for item in rows:
            validate_translation(item.get("text"))
    except (TypeError, KeyError, ValueError) as exc:
        raise ResponseParseError("段落格式不正确") from exc
    if sorted(numbers) != sorted(wanted):
        raise ResponseParseError("重译行号缺失、重复或与选择不符")
    return {"translations": rows, **coerce_term_payload(data)}


def coerce_term_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """整章、精修和局部重译共用错误检查及四类词条的规范化。"""
    if (data.get("error") or data.get("refusal") or data.get("success") is False
            or data.get("status") in ("error", "failed")):
        raise ResponseParseError("模型返回了错误对象")

    return {
        "new_fixed_terms": _as_str_map(_pick(data, _FIXED_KEYS) or {}),
        "new_contextual_terms": _as_context_map(_pick(data, _CONTEXT_KEYS) or {}),
        "new_aesthetic_sentences": _as_str_map(_pick(data, _AESTHETIC_KEYS) or {}),
        "new_cultural_nuances": _as_str_map(_pick(data, _CULTURE_KEYS) or {}),
    }


def looks_like_english_prose(text: str) -> bool:
    """判断一段纯文本是否像"英文译文"（用于解析失败时兜底挽救）。"""
    from . import text as nktext

    if not text or len(text.strip()) < 20:
        return False
    if nktext.has_cjk(text):
        return False
    sample = text[:4000]
    ascii_letters = sum(1 for ch in sample if ch.isascii() and (ch.isalpha() or ch.isspace()))
    return ascii_letters / max(1, len(sample)) > 0.75


def salvage_plain_translation(text: str) -> Optional[Dict[str, Any]]:
    """模型没按 JSON 输出、但正文本身是像样的英文时，直接当成译文使用。

    比直接失败重跑一整章更划算，但调用方应当记录一条明显的警告。
    """
    if not looks_like_english_prose(text):
        return None
    stripped = text.strip()
    stripped = re.sub(r"^```[a-zA-Z]*\s*", "", stripped)
    stripped = re.sub(r"\s*```$", "", stripped)
    if stripped.lstrip().startswith(("{", "[")) or re.search(r'"translated_content"\s*:', stripped):
        return None
    return coerce_translation_payload({"translated_content": stripped.strip()})


def extract_usage(response) -> Dict[str, int]:
    """抽取 token 用量，便于统计成本。"""
    usage = getattr(response, "usage", None)
    if not usage:
        return {}
    fields = ("prompt_tokens", "completion_tokens", "total_tokens")
    result = {}
    for field in fields:
        value = getattr(usage, field, None)
        if isinstance(value, int):
            result[field] = value
    return result


def record_usage(total: Optional[Dict[str, int]], response) -> None:
    """Count every metered reply, including retries that fail local validation."""
    if total is not None:
        for field, value in extract_usage(response).items():
            total[field] = total.get(field, 0) + value
