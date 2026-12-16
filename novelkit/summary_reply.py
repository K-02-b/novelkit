"""Strict summary replies. Diagnostics must never include provider-controlled text."""

from __future__ import annotations

import json
import re

from . import llm, subscriptions, text

# Allow a short introduction or footer and a matching Markdown fence. Decode
# from the first opening to the last closing brace, never a nested candidate.
_OBJECT = re.compile(
    r'[^{}\[\]"`]{0,200}(```(?:json)?\s*)?(\{.*\})(?(1)\s*```)[^{}\[\]"`]{0,200}',
    re.IGNORECASE | re.DOTALL,
)
_FILTER = "模型触发内容过滤（content_filter）"
_REFUSAL = "模型明确拒绝回答（refusal）"
_LENGTH = "模型输出被截断（length），请检查输出上限"
_EMPTY = "模型返回空回复"
_CONTEXT = "超出模型上下文窗口，请核对模型限制"


class InvalidReply(ValueError):
    """A fixed diagnostic and whether a corrected reply can be requested."""

    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


def _unique_fields(pairs):
    # Do not let a second key silently override a summary, refusal or error.
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def validate(data, final: bool) -> dict:
    """Apply the same field checks to fresh replies and saved notes."""
    if not isinstance(data, dict):
        raise InvalidReply("回复必须是一个 JSON 对象")
    if data.get("refusal"):
        raise InvalidReply(_REFUSAL, retryable=False)
    if data.get("error") or data.get("success") is False:
        raise InvalidReply("模型返回错误对象", retryable=False)
    result = {}
    for key in ("summary", "brief") if final else ("summary",):
        if key not in data:
            raise InvalidReply(f"JSON 缺少 {key} 字段")
        value = data[key]
        if not isinstance(value, str):
            raise InvalidReply(f"{key} 字段必须是字符串")
        if len(value) > 4096:
            raise InvalidReply(f"{key} 字段超过 4096 字")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value):
            raise InvalidReply(f"{key} 字段含非法字符")
        if not value.strip():
            raise InvalidReply(f"{key} 字段为空")
        if not text.has_cjk(value):
            raise InvalidReply(f"{key} 字段不含中文")
        result[key] = value.strip()
    return result


def parse(response, final: bool) -> dict:
    """Check completion status before trusting even a syntactically valid object."""
    if getattr(response, "error", None):
        raise InvalidReply("服务返回错误对象", retryable=False)
    choices = getattr(response, "choices", None)
    if not isinstance(choices, (list, tuple)) or not choices:
        raise InvalidReply("模型未返回候选结果（空回复）")
    choice = choices[0]
    reason = getattr(choice, "finish_reason", None)
    message = getattr(choice, "message", None)
    if reason == "content_filter":
        raise InvalidReply(_FILTER, retryable=False)
    if reason == "refusal" or getattr(message, "refusal", None):
        raise InvalidReply(_REFUSAL, retryable=False)
    if reason == "length":
        raise InvalidReply(_LENGTH)
    if reason == "context_length_exceeded":
        raise InvalidReply(_CONTEXT, retryable=False)
    if reason == "error":
        raise InvalidReply("服务返回错误状态", retryable=False)
    if reason not in (None, "stop"):
        raise InvalidReply("模型返回异常的结束状态（finish_reason）", retryable=False)

    content = getattr(message, "content", None)
    if content is None:
        raise InvalidReply(_EMPTY)
    if not isinstance(content, str):
        raise InvalidReply("模型回复不是文本")
    if len(content) > 32768:
        raise InvalidReply("模型回复超过 32768 字")
    content = content.strip()
    if not content:
        raise InvalidReply(_EMPTY)
    match = _OBJECT.fullmatch(content)
    if not match:
        raise InvalidReply("JSON 格式错误，需要一个完整的 JSON 对象")
    try:
        data = json.loads(match[2], object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise InvalidReply("JSON 语法错误、字段重复或嵌套过深") from None
    return validate(data, final)


def classify_exception(exc: Exception) -> InvalidReply:
    """Classify SDK and transport failures without printing their messages."""
    name = type(exc).__name__
    code = getattr(exc, "code", None)
    if name == "ContentFilterFinishReasonError" or code in (
        "content_filter",
        "content_policy_violation",
    ):
        return InvalidReply(_FILTER, retryable=False)
    if name == "LengthFinishReasonError":
        return InvalidReply(_LENGTH)
    if code == "context_length_exceeded":
        return InvalidReply(_CONTEXT, retryable=False)
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and 400 <= status < 600:
        if status in (401, 403):
            tip = "请检查密钥和模型访问权限"
        elif status == 429:
            tip = "请检查模型限流和剩余额度"
        elif status >= 500:
            tip = "模型服务异常，请稍后再试"
        else:
            tip = "请核对接口地址、模型和参数"
        return InvalidReply(f"HTTP {int(status)}，{tip}", retryable=False)
    if isinstance(exc, (llm.ResponseParseError, json.JSONDecodeError)):
        return InvalidReply("无法解析模型服务返回的 JSON")
    if isinstance(exc, subscriptions.EmptyResponse):
        return InvalidReply(_EMPTY)
    if isinstance(exc, subscriptions.Error):
        return InvalidReply("订阅调用失败，请检查登录状态、模型和额度", retryable=False)
    if (
        isinstance(exc, TimeoutError)
        or name.endswith("Timeout")
        or name == "APITimeoutError"
    ):
        return InvalidReply("模型请求超时，请检查网络或服务状态", retryable=False)
    if isinstance(exc, ConnectionError) or name in (
        "APIConnectionError",
        "ConnectError",
    ):
        return InvalidReply("无法连接模型服务，请检查网络和接口地址", retryable=False)
    return InvalidReply("总结请求失败，请检查模型配置和服务状态", retryable=False)
