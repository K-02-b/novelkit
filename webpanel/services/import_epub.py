"""EPUB 扫描与选择性导入。原始上传在解析后立即清理，仅暂存提取的文字。"""

from __future__ import annotations

import base64
import binascii
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from novelkit.epub_order import EpubError, read_documents  # noqa: E402
from novelkit import config as nkconfig, storage  # noqa: E402

# 作品写到哪里：工作区根目录（works/，可用 NOVELKIT_WORKSPACE 覆盖）。
_WORKSPACE_ROOT = nkconfig.workspace_root()

_SCAN_LOCK = threading.Lock()
_SCANS: Dict[str, Dict[str, Any]] = {}
_MAX_SCANS = 8
_SCAN_TTL = 30 * 60


def _expire_scans() -> None:
    now = time.monotonic()
    for key, entry in list(_SCANS.items()):
        if entry["expires"] <= now:
            _SCANS.pop(key)


def _get_scan(scan_id: str):
    with _SCAN_LOCK:
        _expire_scans()
        return _SCANS.get(scan_id)


def _require_deps() -> None:
    try:
        import ebooklib  # noqa: F401
        import bs4  # noqa: F401
    except ImportError as exc:
        raise EpubError(
            "缺少依赖 ebooklib / beautifulsoup4，请用 .venv/bin/python 启动面板，"
            "或执行：.venv/bin/pip install EbookLib beautifulsoup4"
        ) from exc


def parse_bytes(data: bytes):
    """Parse a book without creating files in the workspace."""
    _require_deps()
    if not data:
        raise EpubError("上传内容为空")

    from ebooklib import epub

    try:
        with tempfile.TemporaryDirectory(prefix="panel_epub_") as folder:
            tmp_path = Path(folder) / "book.epub"
            tmp_path.write_bytes(data)
            book = epub.read_epub(str(tmp_path))
    except Exception as exc:
        raise EpubError(f"无法解析 EPUB：{type(exc).__name__}: {exc}") from exc

    return read_documents(book)


def remember(items, texts, *, kind="epub"):
    scan_id = uuid.uuid4().hex[:12]
    with _SCAN_LOCK:
        _expire_scans()
        if len(_SCANS) >= _MAX_SCANS:
            _SCANS.pop(next(iter(_SCANS)))
        _SCANS[scan_id] = {"items": items, "texts": texts, "kind": kind,
                           "expires": time.monotonic() + _SCAN_TTL}
    return scan_id


def style_scan(scan_id):
    data = _get_scan(scan_id)
    if data is None or data["kind"] != "style":
        raise EpubError("参考书扫描已过期，请重新上传")
    return data


def scan_bytes(data: bytes, filename: str = "upload.epub") -> Dict[str, Any]:
    items, texts, suggested_intro, suggested_body_start = parse_bytes(data)
    scan_id = remember(items, texts)
    return {
        "ok": True,
        "scan_id": scan_id,
        "filename": filename,
        "bytes": len(data),
        "items": items,
        "suggested_intro": suggested_intro,
        "suggested_body_start": suggested_body_start,
        "document_count": len(items),
    }


def preview(scan_id: str, index: int, *, chars: int = 2000) -> Dict[str, Any]:
    entry = _get_scan(scan_id)
    if entry is None or entry["kind"] != "epub":
        return {"ok": False, "error": "扫描结果已过期，请重新上传"}
    for item in entry["items"]:
        if item["index"] == index:
            return {"ok": True, "index": index, "title": item["title"],
                    "text": entry["texts"][index][:chars]}
    return {"ok": False, "error": "条目不存在"}


def _valid_work_name(name: str) -> bool:
    """作品名校验：与「编辑 → 重命名作品」共用同一套规则（见 services.works）。"""
    from .works import valid_work_name

    return valid_work_name(name)


def discard(scan_id: str) -> None:
    with _SCAN_LOCK:
        _SCANS.pop(scan_id, None)


@storage.locked()
def commit(scan_id: str, work: str, *, include_intro: bool, intro_index: Optional[int],
           body_indices: List[int], start_number: int = 1, overwrite: bool = False) -> Dict[str, Any]:
    """把选中的条目写入作品目录：简介 -> 0_origin.txt，正文 -> N_origin.txt。"""
    entry = _get_scan(scan_id)
    if entry is None or entry["kind"] != "epub":
        return {"ok": False, "error": "扫描结果已过期，请重新上传"}

    work = work.strip()
    if not _valid_work_name(work):
        return {"ok": False,
                "error": "作品名里不能包含 / \\ 或其它特殊字符，也不能使用保留目录名"}
    work_dir = (_WORKSPACE_ROOT / work).resolve()
    try:
        work_dir.relative_to(_WORKSPACE_ROOT.resolve())
    except ValueError:
        return {"ok": False, "error": "非法的作品目录"}

    items_by_index = {item["index"]: item for item in entry["items"]}
    intro_idx = intro_index if (include_intro and intro_index is not None) else None
    # 简介只以 0_origin.txt 的形式导入一次：前端会把它变灰，但接口也不能重复写
    skipped_intro = intro_idx is not None and intro_idx in body_indices
    if start_number < 0 or (start_number == 0 and intro_idx is not None):
        return {"ok": False, "error": "章号不能为负数，导入简介时正文从第 1 章或更高开始"}
    if include_intro and (intro_idx not in items_by_index or items_by_index[intro_idx]["empty"]):
        return {"ok": False, "error": "请选择非空简介"}
    indices = set(body_indices)
    if not indices.issubset(items_by_index) or any(items_by_index[i]["empty"] for i in indices):
        return {"ok": False, "error": "所选条目不存在或内容为空，请重新选择"}
    selected = [it for it in entry["items"] if it["index"] in indices
                and it["index"] != intro_idx and not it["empty"]]
    if not selected:
        return {"ok": False, "error": "没有选中任何正文章节"}

    texts = entry["texts"]
    work_dir.mkdir(parents=True, exist_ok=True)

    planned: List[Dict[str, Any]] = []
    if intro_idx is not None and intro_idx in texts:
        planned.append({"index": intro_idx, "number": 0,
                        "title": items_by_index.get(intro_idx, {}).get("title", "简介"),
                        "chars": len(texts[intro_idx])})
    for offset, item in enumerate(selected):
        planned.append({"index": item["index"], "number": start_number + offset,
                        "title": item["title"], "chars": len(texts.get(item["index"], ""))})

    existing = [p["number"] for p in planned
                if (work_dir / f"{p['number']}_origin.txt").exists()]
    if existing and not overwrite:
        return {"ok": False,
                "error": f"目标目录已有 {len(existing)} 个同名文件（如 "
                         f"{existing[:5]}），如确认覆盖请勾选「覆盖已有文件」",
                "existing": existing}

    files = {work_dir / f"{plan['number']}_origin.txt": texts[plan["index"]] for plan in planned}
    storage.replace_many(files)
    written = [path.name for path in files]

    # 写入的编号永远是连续的（1..N），所以"编号缺口"没有意义；
    # 真正会漏东西的是**原书章节号**不连续：勾选时漏掉了某一章。
    source_numbers = sorted({it["chapter_number"] for it in selected
                             if it["chapter_number"] is not None})
    missing_chapters = []
    for left, right in zip(source_numbers, source_numbers[1:]):
        if len(missing_chapters) >= 100:
            break
        missing_chapters.extend(range(left + 1, min(right, left + 101 - len(missing_chapters))))
    return {
        "ok": True,
        "work": work,
        "written": written,
        "count": len(written),
        "planned": planned,
        "skipped_intro": skipped_intro,
        "missing_chapters": missing_chapters,
        "existing_overwritten": existing if overwrite else [],
    }


def decode_base64(payload: str) -> bytes:
    try:
        return base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise EpubError(f"base64 解码失败: {exc}") from exc
