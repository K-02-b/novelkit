"""Book-local cover drafts. Mutations are called under storage.locked()."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import storage, text

MAX_UPLOAD = 10 * 1024**2
MAX_PIXELS = 24_000_000
FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
KINDS = ("genre", "content", "generated")
MODES = ("auto", "images", "chat", "responses")


class Error(ValueError):
    """Local validation errors safe to display."""


def field(value, limit, label):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value)
    ):
        raise Error(f"请检查{label}，最多 {limit} 字")
    return value.strip()


def settings(raw):
    if not isinstance(raw, dict):
        raise Error("请检查封面配置")
    result = {}
    for role in ("summary", "image"):
        if role not in raw:
            continue
        choice = raw[role]
        if not isinstance(choice, dict):
            raise Error("请选择配置组和模型")
        row = result[role] = {
            "profile_id": field(choice.get("profile_id", ""), 32, "配置组"),
            "model": field(choice.get("model", ""), 256, "模型"),
        }
        if role == "image":
            row["mode"] = choice.get("mode", "auto")
            if row["mode"] not in MODES:
                raise Error("请选择有效的生图方式")
    return result


def _folder(work):
    if work.is_symlink() or not work.is_dir():
        raise storage.Conflict("作品已移动或删除，请刷新工作台")
    folder = work / ".covers"
    if folder.is_symlink() or (folder / "state.json").is_symlink():
        raise Error("封面目录和记录不能是符号链接")
    return folder


def _path(work, token, thumb=False):
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
        raise Error("无效的图片编号")
    path = _folder(work) / (token + (".thumb" if thumb else ".img"))
    if path.is_symlink():
        raise Error("不能使用符号链接作为图片")
    return path


def read(work: Path):
    path = _folder(work) / "state.json"
    info = work.stat()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = b"{}"
    try:
        data = json.loads(raw)
        assets = []
        ids = set()
        for item in data.get("assets", []):
            _path(work, item["id"])
            if item["id"] in ids:
                raise ValueError
            ids.add(item["id"])
            if item["kind"] not in KINDS or item["format"] not in FORMATS:
                raise ValueError
            assets.append(
                {
                    key: item[key]
                    for key in (
                        "id",
                        "kind",
                        "format",
                        "width",
                        "height",
                        "name",
                        "created",
                        "instruction",
                        "model",
                        "source_id",
                        "digest",
                    )
                }
            )
        selected = data.get("selected_id", "")
        if selected != "" and not any(
            item["id"] == selected and item["kind"] != "genre" for item in assets
        ):
            raise ValueError
        return {
            "version": hashlib.sha256(
                f"{info.st_dev}:{info.st_ino}:".encode() + raw
            ).hexdigest(),
            "settings": settings(data.get("settings", {})),
            "summary": field(data.get("summary", ""), 12000, "整书总结"),
            "brief": field(data.get("brief", ""), 6000, "美术描述"),
            "source_version": data.get("source_version", ""),
            "selected_id": data.get("selected_id", ""),
            "assets": assets,
        }
    except (ValueError, AttributeError, TypeError, KeyError, RecursionError) as exc:
        raise Error("封面记录损坏，请先检查作品目录下的 .covers/state.json") from exc


def checked(work, expected):
    data = read(work)
    if data["version"] != expected:
        raise storage.Conflict("封面或配置已变更，请刷新页面后再试")
    return data


def save(work, data):
    folder = _folder(work)
    folder.mkdir(mode=0o700, exist_ok=True)
    content = json.dumps(
        {k: v for k, v in data.items() if k != "version"}, ensure_ascii=False
    )
    text.write_text_atomic(str(folder / "state.json"), content, mode=0o600)
    return read(work)


def asset_url(work, token):
    return f"/api/works/{quote(work.name, safe='')}/cover/assets/{token}"


def thumbnail(work):
    try:
        if not (work / ".covers" / "state.json").is_file():
            return ""
        token = read(work)["selected_id"]
        if token and _path(work, token, True).is_file():
            return asset_url(work, token) + "?thumb=1"
    except (Error, OSError, storage.Conflict):
        # A broken draft should never hide a book from the shelf.
        pass
    return ""


def find(data, token):
    for item in data["assets"]:
        if item["id"] == token:
            return item
    raise Error("未找到这张图片，请刷新页面")


def image_bytes(work, item, thumb=False):
    path = _path(work, item["id"], thumb)
    if not path.is_file() or path.stat().st_size > 20 * 1024**2:
        raise Error("封面文件丢失或大小异常")
    raw = path.read_bytes()
    if not thumb and hashlib.sha256(raw).hexdigest() != item["digest"]:
        raise Error("图片文件已在面板外变更，请重新上传")
    return raw


def decode(value):
    if not isinstance(value, str) or len(value) > (MAX_UPLOAD + 2) // 3 * 4:
        raise Error("每张参考图最多 10 MiB")
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise Error("图片数据不完整") from exc
    if len(raw) > MAX_UPLOAD:
        raise Error("每张参考图最多 10 MiB")
    return raw


def inspect_image(raw, *, outbound=False):
    """Validate pixels, apply EXIF orientation, never send location/metadata."""
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise Error("处理图片需要 Pillow，请先更新 requirements.txt 中的依赖") from exc
    try:
        with Image.open(io.BytesIO(raw), formats=list(FORMATS)) as image:
            if image.width * image.height > MAX_PIXELS or max(image.size) > 16384:
                raise Error("图片不得超过 2400 万像素，单边不超过 16384 像素")
            if getattr(image, "n_frames", 1) != 1:
                raise Error("请上传单帧静态图片")
            fmt = image.format
            image.load()
            ImageOps.exif_transpose(image, in_place=True)
            width, height = image.size
            image.thumbnail((2560, 2560) if outbound else (240, 360))
            canvas = Image.new("RGB", image.size, "white")
            if "A" in image.getbands() or image.has_transparency_data:
                rgba = image.convert("RGBA")
                canvas.paste(rgba, mask=rgba.getchannel("A"))
            else:
                canvas.paste(image.convert("RGB"))
            output = io.BytesIO()
            canvas.save(output, format="JPEG", quality=94 if outbound else 85)
            return fmt, width, height, output.getvalue()
    except Error:
        raise
    except Exception as exc:
        raise Error("无法读取图片，请使用有效的 PNG、JPEG 或 WebP 文件") from exc


def add(work, data, kind, name, raw, *, model="", instruction="", source_id=""):
    if kind not in KINDS:
        raise Error("请选择图片用途")
    if (
        kind != "generated"
        and sum(a["kind"] != "generated" for a in data["assets"]) >= 6
    ):
        raise Error("最多上传 6 张参考图")
    if kind != "generated" and len(raw) > MAX_UPLOAD:
        raise Error("每张参考图最多 10 MiB")
    if len(raw) > 20 * 1024**2:
        raise Error("图片过大")
    fmt, width, height, thumb = inspect_image(raw)
    token = uuid.uuid4().hex
    data["assets"].append(
        {
            "id": token,
            "name": name or "参考图",
            "kind": kind,
            "format": fmt,
            "width": width,
            "height": height,
            "model": model,
            "instruction": instruction,
            "source_id": source_id,
            "created": datetime.now(timezone.utc).isoformat(),  # noqa: UP017 - Python 3.10
            "digest": hashlib.sha256(raw).hexdigest(),
        }
    )
    folder = _folder(work)
    folder.mkdir(mode=0o700, exist_ok=True)
    created = []
    try:
        for small, content in ((False, raw), (True, thumb)):
            path = _path(work, token, small)
            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
            created.append(path)
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        return save(work, data)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def remove(work, data, token):
    item = find(data, token)
    if token == data["selected_id"]:
        raise Error("请先改选其他正式封面")
    paths = [_path(work, token, thumb) for thumb in (False, True)]
    data["assets"].remove(item)
    result = save(work, data)
    for path in paths:
        path.unlink(missing_ok=True)
    return result
