"""Opt-in, local English style references. These never enter the story corpus.

Each imported book holds immutable chapter snapshots and one editable manifest.
Only a specific work's settings can enable its use in translation.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import statistics
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import signals, storage, text

LIBRARY = ".styles"
SETTINGS = "style.json"
SOURCE_ID = ".style-source-id"
MAX_PINS = 4
MAX_GUIDE = 800
MAX_CHAPTERS = 3000
MAX_BYTES = 24 * 1024 * 1024
MAX_EXCERPT = 320
MAX_BLOCK = 4200
_ID = re.compile(r"[a-f0-9]{32}")
_WORD = re.compile(r"[A-Za-z]+(?:[-’'][a-zA-Z]+)*")
_QUOTE = re.compile(r'^[“"‘「『—]')
_SCENES = {
    "系统": re.compile(
        r"【[^】\n]+】|\[[^]\n]+\]|等级|经验值|属性点|\b(?:XP|exp|HP|level up|stats|quest complete)\b",
        re.IGNORECASE,
    ),
    "动作": re.compile(
        r"拔剑|挥剑|扑向|冲向|猛地|砍|刺向|劈|闪避|飞踢|跃起|出拳|抡起|开枪|\b(?:swing|swung|dodg\w*|slashed|lung\w+|struck|strik\w+|punch\w*|sprint\w*|leapt|parried|fired)\b",
        re.IGNORECASE,
    ),
    "内心": re.compile(
        r"心想|心里|暗想|不由得|寻思|他想，|她想，|暗自|\b(?:thought|wondered|realized|realised|felt|wished)\b",
        re.IGNORECASE,
    ),
}


class StyleError(ValueError):
    pass


def scene(value: str) -> str:
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not lines:
        return "叙述"
    counts = {
        name: sum(bool(pattern.search(line)) for line in lines) for name, pattern in _SCENES.items()
    }
    counts["对白"] = sum(signals.dialogue(line) for line in lines)
    best = max(counts, key=counts.get)
    return best if counts[best] * 3 >= len(lines) else "叙述"


def _short(value, name, limit, *, empty=False):
    if (
        not isinstance(value, str)
        or (not empty and not value.strip())
        or len(value.strip()) > limit
    ):
        raise StyleError(f"{name}应为{'' if empty else '非空'}文本，最多 {limit} 字符")
    return value.strip()


def tags(values) -> list[str]:
    if not isinstance(values, list) or len(values) > 12:
        raise StyleError("每条记录最多设 12 个分类")
    unique = {}
    for value in values:
        normalized = " ".join(unicodedata.normalize("NFKC", _short(value, "分类", 32)).split())
        unique.setdefault(normalized.casefold(), _short(normalized, "分类", 32))
    return list(unique.values())


def _flag(data, key, default=False):
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise StyleError("选项必须是布尔值")
    return value


def _book(root: Path, book_id: str) -> Path:
    if not isinstance(book_id, str) or not _ID.fullmatch(book_id):
        raise StyleError("参考书编号无效")
    folder = root / LIBRARY / book_id
    if folder.parent.is_symlink() or folder.is_symlink():
        raise StyleError("参考目录无效")
    return folder


def _json(path: Path) -> dict:
    if path.is_symlink():
        raise StyleError("无效的参考文件")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, FileNotFoundError) as exc:
        raise StyleError("参考记录不存在或格式错误，请刷新后检查") from exc
    if not isinstance(result, dict):
        raise StyleError("参考记录格式错误")
    return result


def _save(path: Path, data: dict):
    if path.is_symlink():
        raise StyleError("无效的参考文件")
    data["version"] = uuid.uuid4().hex
    text.write_text_atomic(str(path), json.dumps(data, ensure_ascii=False, indent=2), mode=0o600)


def book(root, book_id):
    data = _json(_book(root, book_id) / "book.json")
    if data.get("id") != book_id or not isinstance(data.get("chapters"), list):
        raise StyleError("参考书信息损坏")
    return data


def catalog(root: Path):
    directory = root / LIBRARY
    if not directory.is_dir() or directory.is_symlink():
        return []
    items = []
    for folder in directory.iterdir():
        if _ID.fullmatch(folder.name) and folder.is_dir() and not folder.is_symlink():
            items.append(book(root, folder.name))
    return sorted(items, key=lambda b: (b["title"].casefold(), b["id"]))


def chapter_text(root, book_id, num):
    if type(num) is not int or num < 0:
        raise StyleError("章节编号无效")
    path = _book(root, book_id) / f"{num}.txt"
    if path.is_symlink() or not path.is_file():
        raise StyleError("参考章节不存在")
    return path.read_text(encoding="utf-8")


def _profile(num: int, title: str, raw: str):
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) > 1 and lines[0] == title:
        lines.pop(0)
    sizes = [len(_WORD.findall(line)) for line in lines]
    if not sum(sizes):
        raise StyleError(f"第 {num} 章未找到可参考的英文正文")
    return {
        "num": num,
        "title": title[:100],
        "scene": scene("\n".join(lines)),
        "tones": signals.tones("\n".join(lines))[:3],
        "words": sum(sizes),
        "median": statistics.median(sizes),
        "dialogue": round(100 * sum(bool(_QUOTE.match(line)) for line in lines) / len(lines)),
        "digest": hashlib.sha256(raw.encode()).hexdigest(),
    }


def _source_id(work: Path, *, create=False):
    path = work / SOURCE_ID
    if path.is_symlink():
        raise StyleError("作品标识无效")
    if not path.exists():
        if not create:
            return ""
        text.write_text_atomic(str(path), uuid.uuid4().hex, mode=0o600)
    value = path.read_text(encoding="utf-8").strip()
    if not _ID.fullmatch(value):
        raise StyleError("作品标识损坏")
    return value


def add(root: Path, title, categories, chapters, *, source: Path | None = None):
    """Publish all selected chapters together or leave no visible record."""
    key = uuid.uuid4().hex
    folder = _book(root, key)
    title = _short(title, "书名", 120)
    labels = tags(categories)
    if not 1 <= len(chapters) <= MAX_CHAPTERS:
        raise StyleError(f"请选择 1 到 {MAX_CHAPTERS} 个参考章节")
    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    items, size = [], 0
    numbers = set()
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".import-") as staging:
        temp = Path(staging)
        for num, heading, raw in chapters:
            if type(num) is not int or num < 0 or num in numbers:
                raise StyleError("参考章节编号无效或重复")
            numbers.add(num)
            raw = raw.strip()
            size += len(raw.encode())
            if size > MAX_BYTES:
                raise StyleError("参考正文过大，请按卷导入，每卷最多 24 MiB")
            items.append(_profile(num, heading, raw))
            path = temp / f"{num}.txt"
            path.write_text(raw, encoding="utf-8")
            path.chmod(0o600)
        with storage.locked():
            data = {
                "id": key,
                "title": title,
                "tags": labels,
                "guide": "",
                "kind": "translation" if source else "original",
                "source": _source_id(source, create=True) if source else "",
                "chapters": items,
                "words": sum(c["words"] for c in items),
            }
            _save(temp / "book.json", data)
            temp.rename(folder)
    return data


def _verify(data, version):
    if data["version"] != version:
        raise storage.Conflict("文风设置已更新，请刷新后重试")


def edit(root: Path, key: str, changes: dict):
    data = book(root, key)
    _verify(data, changes.get("version"))
    data.update(
        title=_short(changes.get("title"), "书名", 120),
        tags=tags(changes.get("tags")),
        guide=_short(changes.get("guide"), "文风说明", MAX_GUIDE, empty=True),
    )
    if _flag(changes, "refresh_tones"):
        # Only scan snapshots on request. A large import must not block chapter edits.
        for item in data["chapters"]:
            if isinstance(item.get("tones"), list):
                continue
            raw = chapter_text(root, key, item["num"])
            if hashlib.sha256(raw.encode()).hexdigest() != item["digest"]:
                raise StyleError(f"第 {item['num']} 章参考正文已改变，请检查原文件后重试")
            profile = _profile(item["num"], item["title"], raw)
            item.update(scene=profile["scene"], tones=profile["tones"])
    with storage.locked():
        _verify(book(root, key), data["version"])
        _save(_book(root, key) / "book.json", data)
    return data


@storage.locked()
def discard(root: Path, key, version):
    data = book(root, key)
    _verify(data, version)
    trash = root / ".trash"
    if trash.is_symlink():
        raise StyleError("回收站目录无效")
    trash.mkdir(mode=0o700, exist_ok=True)
    _book(root, key).rename(trash / f"style-{key}")


def parse_settings(data):
    if not isinstance(data, dict):
        raise StyleError("文风选项无效")
    pins, seen = [], set()
    selected = data.get("pins", [])
    if not isinstance(selected, list) or len(selected) > MAX_PINS:
        raise StyleError(f"每部作品最多固定 {MAX_PINS} 章")
    for pin in selected:
        if (
            not isinstance(pin, dict)
            or not isinstance(pin.get("book"), str)
            or not _ID.fullmatch(pin["book"])
            or type(pin.get("num")) is not int
            or pin["num"] < 0
        ):
            raise StyleError("固定章节无效")
        pair = pin["book"], pin["num"]
        if pair not in seen:
            pins.append({"book": pair[0], "num": pair[1]})
            seen.add(pair)
    mode = data.get("mode", "both")
    if mode not in ("both", "original", "translation"):
        raise StyleError("参考来源无效")
    return {
        "enabled": _flag(data, "enabled"),
        "auto": _flag(data, "auto", True),
        "excerpts": _flag(data, "excerpts"),
        "mode": mode,
        "pins": pins,
        "tags": tags(data.get("tags", [])),
        "version": data.get("version", ""),
    }


def settings(work: Path):
    path = work / SETTINGS
    return parse_settings(_json(path) if path.exists() else {})


@storage.locked()
def configure(work: Path, payload):
    data = parse_settings(payload)
    _verify(settings(work), data["version"])
    # A user can always opt out, even after removing a pinned book.
    for pin in data["pins"] if data["enabled"] else ():
        if not any(ch["num"] == pin["num"] for ch in book(work.parent, pin["book"])["chapters"]):
            raise StyleError("固定章节已失效，请移除后重试")
    if data["enabled"] and not data["pins"] and not (data["auto"] and data["tags"]):
        raise StyleError("启用前请固定章节，或打开自动匹配并设置作品分类")
    _save(work / SETTINGS, data)
    return data


@dataclass
class Selection:
    scene: str = ""
    tones: list[str] = field(default_factory=list)
    matches: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    block: str = ""


def passage(raw: str, title: str, wanted: str, limit: int = MAX_EXCERPT, *, tones=()) -> str:
    """Pick a coherent window near a matching paragraph, never the metadata."""
    lines = [p.strip() for p in raw.splitlines() if p.strip()]
    if len(lines) > 1 and lines[0] == title:
        lines.pop(0)
    if not lines:
        return ""
    first = max(range(len(lines)), key=lambda n: (
        scene(lines[n]) == wanted, len(set(tones).intersection(signals.tones(lines[n]))) if tones else 0
    ))
    value = lines[first]
    for line in lines[first + 1 : first + 4]:
        if len(value) + len(line) + 1 > limit:
            break
        value += "\n" + line
    if len(value) <= limit:
        return value
    return value[: limit - 1].rsplit(" ", 1)[0] + "…"


def _rank(books, policy, source, number, focus, density, selection):
    """Explicit pins first. Auto candidates must share at least one category."""
    by_id = {item["id"]: item for item in books}
    used, seen = set(), set()
    pinned = 0
    labels = {t.casefold() for t in policy["tags"]}

    def allowed(b, c):
        return not source or b["source"] != source or c["num"] < number

    for pin in policy["pins"]:
        item = by_id.get(pin["book"])
        ch = next((c for c in item["chapters"] if c["num"] == pin["num"]), None) if item else None
        if not ch:
            selection.warnings.append("固定章节已移入回收站，请重新选择")
        elif not allowed(item, ch):
            selection.warnings.append(f"跳过本书当前章或后续译文 · {item['title']} · {ch['title']}")
        else:
            pinned += 1
            used.add(item["id"])
            seen.add(ch["digest"])
            yield item, ch, "固定章节"

    if not policy["auto"] or not labels:
        return
    candidates = []
    for item in books:
        if item["id"] in used or policy["mode"] not in ("both", item["kind"]):
            continue
        overlap = [t for t in item["tags"] if t.casefold() in labels]
        if not overlap:
            continue
        local = bool(source and item["source"] == source)
        options = (c for c in item["chapters"] if allowed(item, c) and c["digest"] not in seen)

        def fit(c):
            return (c["scene"] == focus, len(set(selection.tones).intersection(c.get("tones", []))),
                    -abs(c["dialogue"] - density))

        best = max(
            options,
            key=lambda c: (*fit(c), c["num"] if local else min(c["words"], 500)),
            default=None,
        )
        if best is None:
            continue
        rank = (best["scene"] == focus, len(overlap), local, *fit(best)[1:], bool(item["guide"]))
        why = "、".join(overlap) + (" · 同场景" if best["scene"] == focus else "")
        shared = [t for t in selection.tones if t in best.get("tones", [])]
        if shared:
            why += " · " + "、".join(shared)
        candidates.append((rank, item, best, why))

    # Prefer both original prose and a reviewed translation when both are available.
    candidates.sort(key=lambda t: t[0], reverse=True)
    kinds = {b["kind"] for b in books if b["id"] in used}
    for _ in range(min(2, MAX_PINS - pinned)):
        choices = [entry for entry in candidates if entry[2]["digest"] not in seen]
        if not choices:
            break
        _, item, ch, reason = next(
            (entry for entry in choices if entry[1]["kind"] not in kinds), choices[0]
        )
        kinds.add(item["kind"])
        seen.add(ch["digest"])
        yield item, ch, reason


def _escaped(value: str, limit: int) -> str:
    """Truncate encoded text without splitting an XML entity."""
    escaped = html.escape(value, quote=False)
    if len(escaped) <= limit:
        return escaped
    prefix = escaped[: limit - 1]
    if prefix.rfind("&") > prefix.rfind(";"):
        prefix = prefix[: prefix.rfind("&")]
    return prefix + "…"


def select(work: Path, number: int, content: str, policy=None) -> Selection:
    """Return the same selection for preview, CLI, and model calls. No LLM requests."""
    policy = settings(work) if policy is None else parse_settings(policy)
    if not policy["enabled"]:
        return Selection()
    source = _source_id(work)
    root = work.parent
    result = Selection(scene=scene(content), tones=signals.tones(content)[:3])
    lines = [p.strip() for p in content.splitlines() if p.strip()]
    density = 100 * sum(bool(_QUOTE.match(p)) for p in lines) / max(1, len(lines))
    chosen = list(_rank(catalog(root), policy, source, number, result.scene, density, result))
    if not chosen:
        result.warnings.append("没有匹配的文风参考，仍会使用本书原有上下文")
        return result

    prefix, suffix = "<style_references>\n", "\n</style_references>"
    remaining = MAX_BLOCK - len(prefix) - len(suffix)
    blocks, included = [], set()
    for pos, (item, ch, why) in enumerate(chosen):
        guide = item["guide"] if item["id"] not in included else ""
        if (
            source
            and item["source"] == source
            and any(c["num"] >= number for c in item["chapters"])
        ):
            guide = ""  # A whole-book guide might cover this work's later chapters.
        fragment = ""
        if policy["excerpts"]:
            raw = chapter_text(root, item["id"], ch["num"])
            fragment = passage(raw, ch["title"], result.scene, tones=result.tones)
        # Keep titles, tags, chapter numbers and file paths out of translation prompts.
        attributes = (
            f"参考 {pos + 1} · {'英文原作' if item['kind'] == 'original' else '已选译文'} · "
            f"{ch['scene']} · 段落中位数 {ch['median']:g} 词，"
            f"引号开头段落 {ch['dialogue']}%（描述样本，不是配额）"
        )
        share = remaining // (len(chosen) - pos)
        if ch.get("tones"):
            attributes += " · 样本语气线索：" + "、".join(ch["tones"])
        excerpt = "\n样例片段：" + _escaped(fragment, MAX_EXCERPT) if fragment else ""
        room = share - len(attributes) - len(excerpt) - len("\n文风说明：")
        note = "\n文风说明：" + _escaped(guide, room) if guide and room > 0 else ""
        entry = attributes + note + excerpt
        blocks.append(entry)
        remaining -= len(entry) + 2
        included.add(item["id"])
        result.matches.append(
            {
                "book": item["id"],
                "num": ch["num"],
                "title": item["title"],
                "chapter": ch["title"],
                "kind": item["kind"],
                "scene": ch["scene"],
                "tones": ch.get("tones", []),
                "reason": why,
                "guide": bool(note),
                "excerpt": bool(excerpt),
            }
        )
    result.block = prefix + "\n\n".join(blocks) + suffix
    return result
