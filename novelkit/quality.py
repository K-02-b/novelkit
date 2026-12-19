"""Conservative checks at the boundary between untrusted model output and the book."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from contextlib import contextmanager
from typing import NamedTuple

from . import align, glossary, memory, storage, styles, text, ui

_MEASURES = {
    "km": r"公里|千米|kilomet(?:er|re)s?\b|km\b",
    "cm": r"厘米|公分|centimet(?:er|re)s?\b|cm\b",
    "mm": r"毫米|millimet(?:er|re)s?\b|mm\b",
    "m": r"米|met(?:er|re)s?\b|m\b",
    "kg": r"公斤|千克|kilograms?\b|kg\b",
    "g": r"克|grams?\b|g\b",
    "h": r"小时|钟头|hours?\b|hrs?\b",
    "min": r"分钟|minutes?\b|mins?\b",
    "s": r"秒钟?|seconds?\b|secs?\b",
    "day": r"天|days?\b",
    "year": r"年|years?\b",
    "temp": r"摄氏度|度|°|degrees?\b",
    "percent": r"%|percent\b",
}
_QUANTITY = re.compile(
    r"(?:(?P<sign>零下|负|\b(?:minus|negative)\b(?:\s*[-−])?|[−-])\s*)?"
    r"(?P<value>[0-9]+(?:\.[0-9]+)?)"
    r"\s*(?:[- ]?(?:"
    + "|".join(f"(?P<{k}>{v})" for k, v in _MEASURES.items())
    + r"))?",
    re.IGNORECASE,
)
_WORDS = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?|\d+")
SPELLED_NUMBER = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozen|half|"
    r"hundred|thousand|million|billion|trillion|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)\b",
    re.IGNORECASE,
)
_HAN = re.compile(r"[\u3400-\u9fff]")
# In stat readouts the sign often touches the label, e.g. "HP-30".
_STAT = re.compile(
    r"(?<![a-z])(?:hp|mp|sp|xp|exp|atk|def|str|dex|int|agi|vit)$", re.IGNORECASE
)


def _measures(value):
    result = {}
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", normalized)
    for m in _QUANTITY.finditer(normalized):
        negative = bool(m["sign"])
        if m["sign"] in ("-", "−"):
            prefix = normalized[: m.start()]
            # A joined English compound such as level-30 is unsigned. A standalone
            # -30, a mathematical minus, and Chinese text such as 气温-30 stay signed.
            compound = (
                m["sign"] == "-"
                and m.start("value") == m.end("sign")
                and re.search(r"[A-Za-z]$", prefix)
                and not _STAT.search(prefix)
            )
            # Keep both endpoints (including their units) for dates and ranges.
            negative = not (compound or re.search(r"\d\s*$", prefix))
        number = m["value"].lstrip("0") or "0"
        unit = m.lastgroup if m.lastgroup in _MEASURES else None
        result.setdefault(number, []).append((negative, unit))
    return result


class _Finding(NamedTuple):
    message: str
    blocking: bool = True


def _detail(zh, en, following=""):
    han = len(_HAN.findall(zh))
    words = len(_WORDS.findall(en))
    if (
        (words <= 2 or (words <= 3 and han >= 8))
        and numbers(zh)
        and not numbers(en)
        and not SPELLED_NUMBER.search(en)
    ):
        return _Finding("译文过短且缺少数字，请核对是否漏译")
    if re.search(r"\d", zh) and re.search(r"\d", en):
        before, after = _measures(zh), _measures(en)
        for key in before.keys() & after.keys():
            a, b = before[key], after[key]
            if len(a) != len(b):
                continue
            if sum(x[0] for x in a) != sum(x[0] for x in b):
                return _Finding(f"请核对 {key} 的正负号")
            if all(x[1] for x in a + b) and Counter(a) != Counter(b):
                return _Finding(f"请核对 {key} 的计量单位")
    if (
        (han >= 24 and words * 5 < han)
        or (han >= 15 and words <= 5 and re.search(r"[”」』].{5,}", zh))
        or (
            words <= 8
            and re.search(r"[”」』][^“「『]{13,}$", zh)
            and len(re.findall(r"[，。；]", zh.rsplit("”", 1)[-1])) >= 3
        )
    ):
        # Length alone is weak evidence for a complete, moderately condensed
        # narrative sentence. Keep dialogue, missing numbers and severe cuts gated.
        condensed = (
            words >= 5
            and words * 8 >= han
            and not re.search(r'["“”「」『』]', zh)
            and not re.search(r"[。！？!?；;]", zh[:-1])
            and len(re.findall(r"[，,、]", zh)) <= 1
            and re.search(r"[.!?]$", en)
            and not (numbers(zh) - numbers(en))
        )
        if condensed:
            return _Finding("译文较短，请核对是否漏译", blocking=False)
        return _Finding("译文过短，请核对漏译的动作或对白")
    if re.search(r"[。！？!?][”」』\"]?$", zh) and re.search(r"[,，][\"'”]?$", en):
        if (
            en.endswith(",")
            and re.match(r"[a-z]", following)
            and not (numbers(zh) - numbers(en))
        ):
            return _Finding("译文在逗号后跨段，请核对衔接", blocking=False)
        return _Finding("译文停在逗号处，请核对是否译完")
    return None


def detail_risk(zh, en):
    """Local review also shows advisory findings that do not prevent publication."""
    finding = _detail(zh, en)
    return finding.message if finding else ""


def numbers(value):
    """Arabic numerals only. Ignore chapter prefixes, normalize grouping and leading zeros."""
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(
        r"^\s*(?:第\s*\d+\s*章|Chapter\s+\d+\s*[:.-]?)", "", value, flags=re.IGNORECASE
    )
    value = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", value)
    return Counter(
        n.lstrip("0") or "0" for n in re.findall(r"[0-9]+(?:\.[0-9]+)?", value)
    )


def risk(
    source, candidate, terms, payload, *, draft="", allowed_terms=(), warnings=None
):
    """Catch obvious substitutions. Omission of a digit alone can mean it was spelled out."""
    originals, revised = (
        align.split_paragraphs(source),
        align.split_paragraphs(candidate),
    )
    if len(originals) >= 4 and len(revised) * 3 < len(originals):
        return "译文段落大量合并，无法可靠对齐"
    if len(originals) == len(revised):
        for row, (zh, en) in enumerate(zip(originals, revised), 1):
            following = revised[row] if row < len(revised) else ""
            finding = _detail(zh, en, following)
            if finding:
                message = (
                    f"第 {row} 段" if len(originals) > 1 else ""
                ) + finding.message
                if finding.blocking:
                    return message
                if warnings is not None:
                    warnings.append(message)
            before, after = numbers(zh), numbers(en)
            if before - after and after - before:
                return f"第 {row} 段的数字不一致"
    old, new = numbers(source), numbers(candidate)
    if old - new and new - old:
        return "原文和译文中的数字不一致"
    if draft:
        if len(align.split_paragraphs(draft)) == len(originals) and len(revised) != len(
            originals
        ):
            return "修订破坏了原有的段落对应关系"
        if (old & numbers(draft)) - new:
            return "修订丢失了原译文中的数字"
        if text.has_cjk(candidate) and not text.has_cjk(draft):
            return "修订引入中文残留"
        if not text.check_chapter_heading(source, draft) and text.check_chapter_heading(
            source, candidate
        ):
            return "修订破坏了章节标题"
        if (len(draft) >= 200 and len(candidate) < len(draft) / 2) or (
            len(draft) >= 45 and len(candidate) < len(draft) / 3
        ):
            return "修订比初稿明显缩短"
    for key, expected in terms.get("fixed_terms", {}).items():
        if key not in source or not expected or expected in candidate:
            continue
        proposed = payload.get("new_fixed_terms", {}).get(key, "")
        if key not in allowed_terms and draft and expected in draft:
            return f"修订丢失固定译名「{key}」"
        if (
            key not in allowed_terms
            and proposed
            and proposed != expected
            and proposed in candidate
        ):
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


def revise_rows(source, draft, revision, selected):
    """Only accept text and new term suggestions from authorized paragraphs."""
    zh = align.split_paragraphs(source)
    before = align.split_paragraphs(draft["translated_content"])
    if len(zh) != len(before):
        raise ValueError("修订未与初稿逐段对齐")
    if not selected or any(
        type(i) is not int or not 1 <= i <= len(zh) for i in selected
    ):
        raise ValueError("修订缺少有效段号")
    selected = set(selected)
    if "translations" in revision:
        after = list(before)
        for item in revision["translations"]:
            value = item["text"].strip()
            if len(value.splitlines()) != 1:
                raise ValueError("单段修订不得拆成多段")
            after[int(item["row"]) - 1] = value
    else:
        # Compatibility with providers that still return the entire draft.
        after = align.split_paragraphs(revision["translated_content"])
        if len(after) != len(zh):
            raise ValueError("修订未与初稿逐段对齐")
    # Treat a term spanning both scopes as belonging to the untouched text.
    kept = "\n".join(s for i, s in enumerate(zh, 1) if i not in selected)
    edited = "\n".join(s for i, s in enumerate(zh, 1) if i in selected)
    original_terms = source_terms(draft, source)
    revised_terms = source_terms(revision, edited)
    output = dict(draft)
    for category, terms in original_terms.items():
        for key, value in revised_terms[category].items():
            if key not in kept:
                terms[key] = value
        output["new_" + category] = terms
    output["translated_content"] = "\n".join(
        modified if i in selected else original
        for i, (original, modified) in enumerate(zip(before, after), 1)
    )
    return output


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
    memory_inputs=(),
):
    """Recheck the actual inputs under the same lock as publication."""
    with storage.locked():
        try:
            store.reset(keep_chapters=True)
            current = store.merged_for_request(number, include_current=include_current)
            if store.filter_for_content(current, source, future) != relevant:
                raise storage.Conflict("任务期间相关术语已改变")
            for focus, nearby, selected in memory_inputs:
                latest = memory.select(
                    work,
                    number,
                    focus,
                    nearby,
                    positions=selected.positions,
                    enabled=not getattr(args, "no_memory", False),
                    term_plans=store.request_plans,
                )
                if (
                    latest.block != selected.block
                    or latest.protected != selected.protected
                ):
                    raise storage.Conflict("任务期间翻译规划、作品记忆或已校译例已改变")
            for focus, previous in style_inputs:
                if (
                    not args.no_style
                    and styles.select(work, number, focus).block != previous
                ):
                    raise storage.Conflict("任务期间文风参考已改变")
        except storage.Conflict as exc:
            storage.keep_pending(work, number, translated, str(exc))
        except (ValueError, OSError):
            storage.keep_pending(
                work, number, translated, "无法复核最新术语、文风参考或作品记忆"
            )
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
        checks = (
            [(None, source, translated)] if checked_rows is None else list(checked_rows)
        )
        if alignment and unsafe_selection(alignment, {row for row, _, _ in checks}):
            storage.keep_pending(
                work,
                number,
                translated,
                "旧译文段落大量合并，选中的部分原文将替换全部英文，请先核对段落对齐",
            )
        notices = []
        for row, original, candidate in checks:
            warnings = []
            if row is None:
                previous = text.read_text(str(work / f"{number}_translated.txt"), "")
            else:
                previous = alignment[row - 1]["en"] if alignment else ""
            problem = risk(
                original,
                candidate,
                relevant,
                payload,
                draft=previous or "",
                allowed_terms=allowed,
                warnings=warnings,
            )
            where = f"第 {row} 行" if row else ""
            if problem:
                storage.keep_pending(
                    work, number, translated, where + problem, expected=revision
                )
            notices.extend(where + message for message in warnings)
        with storage.translation_commit(work, number, revision, translated):
            yield
        if notices:
            ui.warn(
                f"第 {number} 章已保存，有 {len(notices)} 处校对提示，"
                + "、".join(notices[:3])
            )


def reject_regression(source, draft, candidate, relevant, payload):
    problem = risk(source, candidate, relevant, payload, draft=draft)
    if problem:
        ui.warn(f"{problem}，保留上一稿")
    return bool(problem)
