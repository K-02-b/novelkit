"""本地章节编辑：直接在作品目录里读写原文/译文，不再依赖任何发布平台。

设计要点
--------
* **写前备份**：每次保存都把旧文件另存到 `.backups/`，文件名带时间戳，
  改错了可以自己还原（面板不提供"撤销"，但文件一直留着）。
* **原子写**：先写同目录临时文件再 `os.replace`，避免写一半被中断留下半截章节。
* **只认工作区内的作品目录**：作品名由调用方校验过，这里再做一次路径检查，
  防止 `../` 之类把写入引到项目外面去。
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from novelkit import align, config, glossary, preferences, storage, text as nktext  # noqa: E402

_SIDES = {
    "origin": ("{num}_origin.txt", "原文"),
    "translated": ("{num}_translated.txt", "译文"),
}


class EditorError(Exception):
    """参数/路径不合法，调用方据此返回 400。"""


class EditorConflict(EditorError):
    """目标已存在（例如"新建章节"撞上已有文件），调用方据此返回 409。"""


def _resolve_target(work_dir: Path, num: int, side: str) -> Path:
    if side not in _SIDES:
        raise EditorError(f"未知的文本类型：{side}")
    if num < 0:
        raise EditorError("章节号不能为负数")
    name = _SIDES[side][0].format(num=num)
    target = (work_dir / name).resolve()
    try:
        target.relative_to(work_dir.resolve())
    except ValueError as exc:      # pragma: no cover - 作品名已在上游校验
        raise EditorError("目标路径越界") from exc
    return target


def read_text(work_dir: Path, num: int, side: str) -> str:
    target = _resolve_target(work_dir, num, side)
    try:
        return target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise EditorError(f"读取失败：{exc}") from exc


def _backup(target: Path, work_dir: Path) -> str:
    try:
        return storage.backup(target)
    except OSError as exc:
        raise EditorError(f"备份 {target.name} 失败，已停止操作：{exc}") from exc


@storage.locked()
def save_text(work_dir: Path, num: int, side: str, text: str, *,
              create: bool = False, expected: Optional[str] = None,
              manual: bool = False) -> Dict[str, Any]:
    """保存一章的原文或译文。text 为空字符串时**不删除**文件，只写空内容。

    create=True 表示"新建章节"：目标文件已经存在时**拒绝覆盖**，
    避免在"新建章节"里误填了已有章号把现成译文清空。
    """
    if not isinstance(text, str):
        raise EditorError("正文必须是字符串")
    target = _resolve_target(work_dir, num, side)
    label = _SIDES[side][1]

    storage.check_version(work_dir, num, expected)
    if create and target.exists():
        raise EditorConflict(f"第 {num} 章的{label}已经存在，换个章号，或直接在编辑器里打开它修改")

    existed = target.exists()
    previous = read_text(work_dir, num, side)
    changed = not existed or previous != text
    backup = _backup(target, work_dir) if changed else ""
    try:
        if changed:
            from novelkit.text import write_text_atomic
            write_text_atomic(str(target), text)
    except OSError as exc:
        raise EditorError(f"写入失败：{exc}") from exc

    if manual and changed and existed and side == "translated":
        preferences.record(work_dir, num, previous, text)
    return {
        "ok": True,
        "work": work_dir.name,
        "num": num,
        "side": side,
        "label": label,
        "path": target.name,
        "backup": backup,
        "created": not existed,
        "version": storage.version(work_dir, num),
        "chars": len(text),
        "lines": len([line for line in text.splitlines() if line.strip()]),
        "changed": changed,
    }


@storage.locked()
def save_translation_row(work_dir: Path, num: int, row: int, text: str,
                         expected: str) -> Dict[str, Any]:
    """仅替换对照页选中的一行。行号必须绑定到当时的原文和译文版本。"""
    if type(row) is not int or row < 1 or not isinstance(expected, str) or not expected:
        raise EditorError("请重新加载章节后选择要修改的段落")
    if not isinstance(text, str) or not text.strip():
        raise EditorError("请输入译文。如需整段删除，请使用章节编辑器。")
    source = _resolve_target(work_dir, num, "origin")
    target = _resolve_target(work_dir, num, "translated")
    storage.check_version(work_dir, num, expected)
    try:
        zh = align.split_paragraphs(source.read_text(encoding="utf-8"))
        raw = target.read_bytes().decode("utf-8")
        en = align.split_paragraphs(raw)
        if not zh or not en:
            raise EditorError("原文或译文为空，请先使用章节编辑器补齐内容")
        rows = align.align_cached(source, target, zh, en)
        if row > len(rows):
            raise EditorError("找不到指定段落，请刷新后重试")
        updated = align.merge_rows(rows, en, {row: align.split_paragraphs(text)}, raw=raw)
        storage.check_version(work_dir, num, expected)
        backup = storage.replace(target, updated) if updated != raw else ""
    except (ValueError, OSError) as exc:
        raise EditorError(f"无法保存段落：{exc}") from exc
    if updated != raw:
        preferences.record(work_dir, num, raw, updated)
    return {"ok": True, "changed": updated != raw, "backup": backup,
            "version": storage.version(work_dir, num)}


_ORIGIN_RE = re.compile(r"^(\d+)_origin\.txt$")
_TRANSLATED_RE = re.compile(r"^(\d+)_translated\.txt$")


def inventory(work_dir: Path) -> Dict[str, Any]:
    """列出章号范围与缺原文/缺译文的章节，供编辑器做增章与定位。"""
    origins, translation_files, translated = set(), set(), set()
    try:
        names = os.listdir(work_dir)
    except OSError:
        names = []
    for name in names:
        match = _ORIGIN_RE.match(name)
        if match:
            origins.add(int(match.group(1)))
            continue
        match = _TRANSLATED_RE.match(name)
        if match:
            number = int(match.group(1))
            translation_files.add(number)
            if nktext.has_translation(work_dir / name, inventory=True):
                translated.add(number)

    # An empty file is still editable, even when its original is missing.
    numbers = sorted(origins | translation_files)
    return {
        "ok": True,
        "work": work_dir.name,
        "numbers": numbers,
        "missing_origin": sorted(translation_files - origins),
        "missing_translated": sorted(origins - translated),
        "empty_translated": sorted(translation_files - translated),
        "max": numbers[-1] if numbers else 0,
        "next_number": (numbers[-1] + 1) if numbers else 1,
    }


# 删章时要一起带走的每章衍生文件（存在才删）
_CHAPTER_SUFFIXES = (
    "origin.txt", "translated.txt", "back.txt", "review.txt",
    "refine.json",
)


@storage.locked()
def delete_chapter(work_dir: Path, num: int, *, include_glossary: bool = True,
                   expected: Optional[str] = None) -> Dict[str, Any]:
    """删除一章：正文（原文/译文/回译/评审/精修）默认全删，术语库文件可选。

    会先把要删的文件备份到 .backups/，再删除；返回删掉了哪些。
    """
    if num < 0:
        raise EditorError("章节号不能为负数")

    targets = [work_dir / f"{num}_{suffix}" for suffix in _CHAPTER_SUFFIXES]
    if include_glossary:
        targets.append(work_dir / f"glossary_{num}.json")

    storage.check_version(work_dir, num, expected)
    targets = [target for target in targets if target.is_file()]
    backups = [_backup(target, work_dir) for target in targets]
    if not all(backups):
        raise EditorError("备份不完整，取消删除")
    removed = []
    # Allow the last chapter to be recreated from the editor.
    if targets:
        (work_dir / ".novelkit").touch(exist_ok=True)
    for target in targets:
        try:
            target.unlink()
        except OSError as exc:
            raise EditorError(f"删除 {target.name} 失败：{exc}") from exc
        removed.append(target.name)

    if not removed:
        raise EditorError(f"第 {num} 章没有可删除的文件")

    # 章节文件变了，术语总表要跟着重建（章节归属来自各章 glossary 文件）
    try:
        glossary.GlossaryStore(str(work_dir), str(config.GLOBAL_GLOSSARY_PATH)).write_tracker()
    except Exception:  # noqa: BLE001 — tracker 重建失败不该让删除回滚
        pass

    return {"ok": True, "work": work_dir.name, "num": num,
            "removed": removed, "backups": backups, "count": len(removed)}
