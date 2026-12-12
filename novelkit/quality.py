"""Conservative checks at the boundary between untrusted model output and the book."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from contextlib import contextmanager

from . import align, glossary, storage, styles, text, ui


def numbers(value):
    """Arabic numerals only. Ignore chapter prefixes, normalize grouping and leading zeros."""
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"^\s*(?:第\s*\d+\s*章|Chapter\s+\d+\s*[:.-]?)", "", value, flags=re.IGNORECASE)
    value = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", value)
    return Counter(n.lstrip("0") or "0" for n in re.findall(r"[0-9]+(?:\.[0-9]+)?", value))


def risk(source, candidate, terms, payload, *, draft="", allowed_terms=()):
    """Catch obvious substitutions. Omission of a digit alone can mean it was spelled out."""
    originals, revised = align.split_paragraphs(source), align.split_paragraphs(candidate)
    if len(originals) >= 4 and len(revised) * 3 < len(originals):
        return "译文段落大量合并，无法可靠对齐"
    if len(originals) == len(revised) and len(originals) > 1:
        for row, (zh, en) in enumerate(zip(originals, revised), 1):
            before, after = numbers(zh), numbers(en)
            if before - after and after - before:
                return f"第 {row} 段的数字不一致"
    old, new = numbers(source), numbers(candidate)
    if old - new and new - old:
        return "原文和译文中的数字不一致"
    if draft:
        if len(align.split_paragraphs(draft)) == len(originals) and len(revised) != len(originals):
            return "修订破坏了原有的段落对应关系"
        if (old & numbers(draft)) - new:
            return "修订丢失了原译文中的数字"
        if text.has_cjk(candidate) and not text.has_cjk(draft):
            return "修订引入中文残留"
        if not text.check_chapter_heading(source, draft) and text.check_chapter_heading(
            source, candidate
        ):
            return "修订破坏了章节标题"
        if len(draft) >= 200 and len(candidate) < len(draft) / 2:
            return "修订比初稿明显缩短"
    for key, expected in terms.get("fixed_terms", {}).items():
        if key not in source or not expected or expected in candidate:
            continue
        proposed = payload.get("new_fixed_terms", {}).get(key, "")
        if draft and expected in draft:
            return f"修订丢失固定译名「{key}」"
        if key not in allowed_terms and proposed and proposed != expected and proposed in candidate:
            return f"正文使用冲突译名「{key}」"
    return ""


def source_terms(payload, source):
    """Do not let material from references, other chapters or neighbors become book facts."""
    proposed = glossary.build_chapter_glossary(payload)
    for bucket in proposed.values():
        for key in list(bucket):
            if not key or key not in source:
                del bucket[key]
    return proposed


def unsafe_selection(rows, selected):
    """A collapsed old chapter can map all English to only some of the source."""
    if not rows:
        return False
    zh = sum(len(row["zh_parts"]) for row in rows)
    en = sum(len(row["en_parts"]) for row in rows)
    if not en or en * 3 >= zh:
        return False
    omitted = [row for n, row in enumerate(rows, 1) if n not in selected]
    return bool(omitted) and all(not row["en_parts"] for row in omitted)


@contextmanager
def commit(
    work,
    number,
    revision,
    translated,
    *,
    store,
    relevant,
    source,
    future,
    payload,
    args,
    checked_rows=None,
    alignment=None,
    include_current=False,
    style_inputs=(),
):
    """Recheck the actual inputs under the same lock as publication."""
    with storage.locked():
        try:
            store.reset(keep_chapters=True)
            current = (
                store.merged_up_to(number + 1)
                if include_current
                else store.merged_for_translation(number)
            )
            if store.filter_for_content(current, source, future) != relevant:
                storage.keep_pending(work, number, translated, "任务期间相关术语已改变")
            for focus, previous in style_inputs:
                if not args.no_style and styles.select(work, number, focus).block != previous:
                    storage.keep_pending(work, number, translated, "任务期间文风参考已改变")
        except (ValueError, OSError):
            storage.keep_pending(work, number, translated, "无法复核最新术语或文风参考")
        allowed = set()
        if args.allow_term_changes:
            # A requested change can override previous automatic entries only.
            _, changes = store.sanitize_chapter(
                number, source_terms(payload, source), allow_changes=True
            )
            allowed = {
                item["term"]
                for item in changes
                if item["category"] == "fixed_terms" and item["action"] == "overridden"
            }
        # Checking selected rows individually catches numeric swaps between speakers.
        checks = [(None, source, translated)] if checked_rows is None else list(checked_rows)
        if alignment and unsafe_selection(alignment, {row for row, _, _ in checks}):
            storage.keep_pending(
                work,
                number,
                translated,
                "旧译文段落大量合并，选中的部分原文将替换全部英文，请先核对段落对齐",
            )
        for row, original, candidate in checks:
            problem = risk(original, candidate, relevant, payload, allowed_terms=allowed)
            if problem:
                where = f"第 {row} 行" if row else ""
                storage.keep_pending(work, number, translated, where + problem)
        with storage.translation_commit(work, number, revision, translated):
            yield


def reject_regression(source, draft, candidate, relevant, payload):
    problem = risk(source, candidate, relevant, payload, draft=draft)
    if problem:
        ui.warn(f"{problem}，保留上一稿")
    return bool(problem)
