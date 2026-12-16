"""Read documented model metadata only. A missing capability is unknown."""

from __future__ import annotations

import re

MAX_MODELS = 500
_MAX_TOKENS = 1_000_000_000

_FLAGS = {
    "image_input": (
        "image_input",
        "input_image",
        "vision",
        "vision_input",
        "image_understanding",
    ),
    "image_output": (
        "image_output",
        "output_image",
        "image_generation",
        "text_to_image",
    ),
    "text_input": ("text_input", "input_text"),
    "text_output": ("text_output", "output_text", "text_generation"),
}
_LIMITS = {
    "context_length": (
        "context_length",
        "context_window",
        "max_context_length",
        "max_context_tokens",
        "context_limit",
        "context_window_size",
        "max_context_window",
        "max_model_len",
    ),
    "max_output_tokens": (
        "max_output_tokens",
        "max_completion_tokens",
        "output_token_limit",
        "max_output_length",
        "max_completion_length",
    ),
    "max_input_tokens": ("max_input_tokens", "input_token_limit", "max_input_length"),
}


def field(obj, name):
    """Read JSON, SDK model objects and their untyped extra fields."""
    if isinstance(obj, dict):
        return obj.get(name)
    value = getattr(obj, name, None)
    if value is None:
        extra = getattr(obj, "model_extra", None)
        if isinstance(extra, dict):
            return extra.get(name)
    return value


def _get(obj, name):
    value = field(obj, name)
    if value is None and "_" in name:
        head, *tail = name.split("_")
        value = field(obj, head + "".join(word.title() for word in tail))
    return value


def _boolean(value):
    nested = field(value, "supported")
    if nested is not None:
        value = nested
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and len(value) <= 8:
        return {"true": True, "false": False, "1": True, "0": False}.get(
            value.strip().lower()
        )
    return None


def _tokens(value):
    if isinstance(value, str) and re.fullmatch("[0-9]{1,10}", value):
        value = int(value)
    if type(value) is int and 0 < value <= _MAX_TOKENS:
        return value
    return None


def _labels(values):
    if isinstance(values, str) and len(values) <= 512:
        values = re.split(r"[+,|\s]+", values.strip())
    if (
        isinstance(values, (list, tuple))
        and len(values) <= 64
        and all(isinstance(v, str) and 0 < len(v) <= 64 for v in values)
    ):
        return {v.lower().replace("-", "_") for v in values}
    return set()


def _modality(values, media):
    """A directional list is exhaustive. Unrecognized labels cannot prove absence."""
    labels = _labels(values)
    if media in labels:
        return True
    if labels and labels <= {"image", "text", "audio", "video", "file", "embedding"}:
        return False
    return _boolean(field(values, media))


def _flag(row, name, aliases):
    caps = field(row, "capabilities")
    architecture = field(row, "architecture")
    info = _get(row, "model_info")
    media, direction = name.split("_")
    flags = (*aliases, *("supports_" + a for a in aliases))
    # Explicit booleans (including false) take priority over modality lists.
    for source in (row, caps, field(row, "supports"), architecture, info):
        if source is None:
            continue
        for flag in flags:
            answer = _boolean(_get(source, flag))
            if answer is not None:
                return answer
    if _labels(caps).intersection(flags):
        return True
    for source in (row, architecture, caps, info):
        if source is None:
            continue
        modalities = field(source, "modalities")
        for values in (
            _get(source, direction + "_modalities"),
            _get(source, "supported_" + direction + "_modalities"),
            field(modalities, direction),
            field(source, direction) if source is caps else None,
        ):
            answer = _modality(values, media)
            if answer is not None:
                return answer
        answer = _boolean(field(field(modalities, media), direction))
        if answer is not None:
            return answer
        # Legacy OpenRouter format, e.g. "text+image->text".
        signature = field(source, "modality")
        if (
            isinstance(signature, str)
            and len(signature) <= 512
            and signature.count("->") == 1
        ):
            inputs, outputs = signature.split("->")
            answer = _modality(inputs if direction == "input" else outputs, media)
            if answer is not None:
                return answer
    return None


def extract(row):
    """Never echo descriptions, pricing, headers, unknown strings or raw objects."""
    result = {name: _flag(row, name, aliases) for name, aliases in _FLAGS.items()}
    sources = (
        row,
        field(row, "limits"),
        field(row, "capabilities"),
        _get(row, "top_provider"),
        field(row, "architecture"),
        _get(row, "model_info"),
    )
    for name, aliases in _LIMITS.items():
        result[name] = next(
            (
                n
                for source in sources
                if source is not None
                for key in aliases
                if (n := _tokens(_get(source, key))) is not None
            ),
            None,
        )
    # Anthropic pairs max_input_tokens with max_tokens for its output limit.
    if result["max_output_tokens"] is None and _tokens(_get(row, "max_input_tokens")):
        result["max_output_tokens"] = _tokens(_get(row, "max_tokens"))
    return result


def validated(raw, models):
    """Validate the public shape on save and reload. Drop removed model IDs."""
    if not isinstance(raw, dict) or len(raw) > MAX_MODELS:
        raise ValueError("请检查模型能力列表，每组最多 500 个模型")
    result = {}
    for model in models:
        if model not in raw:
            continue
        item = raw[model]
        if not isinstance(item, dict) or len(item) > 32:
            raise ValueError("请检查模型能力数据")
        clean = {}
        for name in (*_FLAGS, *_LIMITS):
            value = item.get(name)
            if value is not None:
                if name in _FLAGS and type(value) is not bool:
                    raise ValueError("模型能力只能为支持、不支持或未知")
                if name in _LIMITS and (
                    type(value) is not int or _tokens(value) is None
                ):
                    raise ValueError("模型 token 上限应为正整数或未知")
            clean[name] = value
        result[model] = clean
    return result
