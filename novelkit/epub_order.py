"""命令行拆分与面板预览共用的 EPUB 阅读顺序、正文提取和章节建议。"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_PREVIEW_CHARS = 320


class EpubError(RuntimeError):
    pass


def ordered_documents(book):
    import ebooklib
    from ebooklib import epub

    docs = {item.get_id(): item for item in book.get_items()
            if item.get_type() == ebooklib.ITEM_DOCUMENT}
    ordered = []
    for ref in book.spine:
        key = ref[0] if isinstance(ref, (tuple, list)) else ref
        item = docs.pop(key, None)
        if item is not None:
            extra = isinstance(ref, (tuple, list)) and len(ref) > 1 and ref[1] == "no"
            ordered.append((item, extra))
    ordered.extend((item, bool(book.spine)) for item in docs.values())
    return sorted(ordered, key=lambda pair: isinstance(pair[0], epub.EpubNav))


def _clean_text(html_bytes: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_bytes, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    body = soup.body or soup
    for tag in body.find_all(["p", "br", "div", "li", "h1", "h2", "h3", "h4", "section"]):
        tag.insert_before("\n")
        tag.insert_after("\n")
    text = body.get_text()
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _guess_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:80]
    return fallback


# --- 条目分类：只认"目录/导航文档" -------------------------------------------
# 不再猜"什么标题是番外/后记/封面"：各种写法太多，猜错比不猜更糟。
# 其它条目一律按"非空即可当正文"对待，由用户在表里自己勾。

# "第01章 免费角色"、"第1章"、"第 12 章 标题"；也接受阿拉伯数字标题（"1. 起点"、"2、"）
_CHAPTER_RE = re.compile(r"^\s*第\s*(\d+)\s*[章回节篇]")
_ARABIC_CHAPTER_RE = re.compile(r"^\s*(\d{1,4})\s*(?:[.、,，:：]|\s)\s*\S")
_BARE_NUMBER_RE = re.compile(r"^\s*(\d{1,4})\s*$")
# 目录/导航文档（文件名或标题）
_TOC_TEXT_RE = re.compile(r"^(目录|目\s*录|contents?|table\s+of\s+contents|toc)$", re.I)
_TOC_NAME_RE = re.compile(r"(^|[^a-z])(toc|nav|contents?)([^a-z]|$)", re.I)


def _plain(text: str) -> str:
    """去掉空白与常见分隔符，便于比较"目录"这类短标题。"""
    return re.sub(r"[\s·・._\-—]+", "", (text or "").strip())


def _is_toc(item: Dict[str, Any]) -> bool:
    title = item.get("title") or ""
    name = Path(item.get("name") or "").stem
    if _TOC_TEXT_RE.match(_plain(title)):
        return True
    return bool(_TOC_NAME_RE.search(name))


def chapter_number(item: Dict[str, Any]) -> Optional[int]:
    """条目对应的章节号；解析不出来返回 None（目录、封面、简介等）。"""
    if item.get("empty") or _is_toc(item):
        return None
    for value in (item.get("title"), Path(item.get("name") or "").stem):
        if not value:
            continue
        text = str(value).strip()
        match = _CHAPTER_RE.match(text) or _ARABIC_CHAPTER_RE.match(text) or _BARE_NUMBER_RE.match(text)
        if match:
            return int(match.group(1))
    return None


def read_documents(book):
    """保留附加文档供面板手选。默认只导入阅读顺序中的非空正文。"""
    from ebooklib import epub

    documents = ordered_documents(book)
    texts = {}
    items: List[Dict[str, Any]] = []
    for index, (item, extra) in enumerate(documents):
        try:
            raw = item.get_content()
        except Exception as exc:
            raise EpubError(f"无法解析文档 {item.get_name()}，已停止以免漏章") from exc
        text = _clean_text(raw)
        texts[index] = text
        entry = {
            "extra": extra,
            "index": index,
            "id": item.get_id() or f"item{index}",
            "name": os.path.basename(item.get_name() or ""),
            "title": _guess_title(text, f"（第 {index} 个条目，无标题）"),
            "chars": len(text),
            "paragraphs": len([line for line in text.splitlines() if line.strip()]),
            "preview": text[:_PREVIEW_CHARS],
            "empty": not text.strip(),
        }
        entry["toc"] = isinstance(item, epub.EpubNav) or _is_toc(entry)
        entry["chapter_number"] = chapter_number(entry)
        items.append(entry)

    if not items:
        raise EpubError("该 EPUB 里没有可用的文档条目")

    usable = [it for it in items if not it["empty"] and not it["toc"] and not it["extra"]]

    # 不做"特殊标题"猜测（封面/版权/番外/后记…各种写法太多，猜错比不猜更糟）。
    # 简介只按位置建议：第一个**编号章节**之前、非目录的最后一条 —— 通常就是"简介"。
    numbered = [it for it in usable if it["chapter_number"] is not None]
    first_numbered = numbered[0]["index"] if numbered else None
    if first_numbered is None:
        suggested_intro = None            # 没有编号章节可参照，就别擅自指认简介
    else:
        before = [it["index"] for it in usable if it["index"] < first_numbered]
        suggested_intro = before[-1] if before else None
    suggested_body_start = first_numbered if first_numbered is not None else (
        usable[0]["index"] if usable else items[0]["index"])

    return items, texts, suggested_intro, suggested_body_start
