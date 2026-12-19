"""Per-book, human-approved continuity. Narration and model guesses are not canon.

Cards are dated snapshots, optionally anchored to the original. Approved bilingual
rows reference both files. Revalidate before reuse, including at the commit boundary.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import align, planned_context, signals, storage, story, styles, text

FILE = "memory.json"
MAX_CARDS = 2000
MAX_EXAMPLES = 5000
MAX_BLOCK = 4200
MAX_QUOTE = 360
PRONOUNS = ("", "she/her", "he/him", "they/them", "it/its")


class MemoryInputError(ValueError):
    pass


def _number(value, name="生效章", *, minimum=0):
    if type(value) is not int or not minimum <= value <= 999999999:
        raise MemoryInputError(f"{name}应为不小于 {minimum} 的整数")
    return value


def _clean(value, name, limit, *, required=False):
    if (
        not isinstance(value, str)
        or len(value.strip()) > limit
        or (required and not value.strip())
    ):
        raise MemoryInputError(f"请检查{name}，最多 {limit} 字")
    return value.strip()


def bind_source(work, chapter, quote, cache=None):
    """Locate a unique quotation and pin the entire containing paragraph(s)."""
    n = _number(chapter, "出处章")
    quote = _clean(quote, "原文引句", MAX_QUOTE, required=True)
    quote = "\n".join(align.split_paragraphs(quote))
    if cache is None:
        cache = {}
    if n not in cache:
        path = work / f"{n}_origin.txt"
        if path.is_symlink() or not path.is_file():
            raise MemoryInputError("找不到出处章节的原文")
        parts = align.split_paragraphs(path.read_text(encoding="utf-8"))
        if len(cache) >= 16:
            cache.clear()
        cache[n] = (parts, "\n".join(parts))
    parts, original = cache[n]
    offset = original.find(quote)
    if offset < 0:
        raise MemoryInputError("本章原文中找不到这段连续引句，请核对出处")
    if original.find(quote, offset + 1) >= 0:
        raise MemoryInputError("引句在本章出现多次，请补充前后文")
    start = original.count("\n", 0, offset)
    span = "\n".join(parts[start : start + quote.count("\n") + 1])
    return {
        "chapter": n,
        "quote": quote,
        "paragraph": start + 1,
        "digest": hashlib.sha256(span.encode()).hexdigest(),
    }


def card_valid(work, card, cache):
    """Cache only within one read. Never implicitly re-anchor moved evidence."""
    source = card.get("source")
    if not source:
        return True
    if work is None:
        return False
    try:
        return source == bind_source(work, source["chapter"], source["quote"], cache)
    except (ValueError, OSError):
        return False


def validate_card(raw):
    if not isinstance(raw, dict):
        raise MemoryInputError("记忆卡格式错误")
    kind = raw.get("kind", "character")
    if kind not in ("character", "setting"):
        raise MemoryInputError("请选人物或设定")
    name = _clean(raw.get("name"), "中文名称", 32, required=True)
    aliases = raw.get("aliases", [])
    if not isinstance(aliases, list) or len(aliases) > 10:
        raise MemoryInputError("别名最多 10 个")
    names = [name, *(_clean(a, "别名", 32, required=True) for a in aliases)]
    if any("\n" in a or not text.has_cjk(a) for a in names):
        raise MemoryInputError("名称和别名应包含原文中的中文")
    if any(
        a in {"我", "你", "他", "她", "它", "您", "他们", "我们", "大家", "自己"}
        for a in names
    ):
        raise MemoryInputError("请用专名或称呼，代词无法唯一定位角色")
    pronouns = raw.get("pronouns", "")
    if pronouns not in PRONOUNS:
        raise MemoryInputError("请检查英文代词")
    facts = _clean(raw.get("facts", ""), "身份、关系或设定", 360)
    voice = _clean(raw.get("voice", ""), "说话习惯", 240) if kind == "character" else ""
    if not (
        facts or voice or (pronouns and kind == "character") or len(set(names)) > 1
    ):
        raise MemoryInputError("请至少填写一项身份、关系、别名、代词或说话习惯")
    card = {
        "kind": kind,
        "name": name,
        "aliases": list(dict.fromkeys(names))[1:],
        "chapter": _number(raw.get("chapter")),
        "facts": facts,
        "voice": voice,
        "pronouns": pronouns if kind == "character" else "",
    }
    source = raw.get("source")
    if source is not None:
        if not isinstance(source, dict):
            raise MemoryInputError("记忆卡出处格式错误")
        n = _number(source.get("chapter"), "出处章")
        if n > card["chapter"]:
            raise MemoryInputError("记忆卡不能早于出处章生效")
        quote = _clean(source.get("quote"), "原文引句", MAX_QUOTE, required=True)
        if not any(name in quote for name in names):
            raise MemoryInputError("原文引句须包含名称或已确认的别名")
        digest = source.get("digest")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise MemoryInputError("出处校验信息缺失，请重新关联原文")
        card["source"] = {
            "chapter": n,
            "quote": quote,
            "paragraph": _number(source.get("paragraph"), "原文段号", minimum=1),
            "digest": digest,
        }
    return card


def _key():
    return uuid.uuid4().hex


def load(work: Path) -> dict:
    path = work / FILE
    if path.is_symlink():
        raise MemoryInputError("记忆文件位置无效")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {"cards": [], "examples": [], "version": "empty"}
    try:
        data = json.loads(raw)
        if not isinstance(data["cards"], list) or not isinstance(
            data["examples"], list
        ):
            raise TypeError
        keys = set()
        for item in data["cards"] + data["examples"]:
            if not re.fullmatch("[a-f0-9]{32}", item["id"]) or item["id"] in keys:
                raise ValueError
            keys.add(item["id"])
        for card in data["cards"]:
            if validate_card(card) != {k: v for k, v in card.items() if k != "id"}:
                raise ValueError
        for item in data["examples"]:
            for k in ("chapter", "row", "zh_start", "en_start", "zh_count", "en_count"):
                _number(
                    item[k], minimum=1 if k in ("row", "zh_count", "en_count") else 0
                )
            if not isinstance(item["zh"], str) or not isinstance(item["digest"], str):
                raise TypeError
    except (ValueError, KeyError, TypeError) as exc:
        raise MemoryInputError(
            "作品记忆格式损坏，请检查 memory.json，未覆盖文件"
        ) from exc
    data["version"] = hashlib.sha256(raw).hexdigest()
    return data


def _paragraphs(work, number):
    return tuple(
        align.split_paragraphs(text.read_text(str(work / f"{number}_{side}.txt"), ""))
        for side in ("origin", "translated")
    )


def _digest(zh, en):
    return hashlib.sha256((zh + "\0" + en).encode()).hexdigest()


def example(work, item, cache):
    """Reject changed or moved text without re-aligning all historical chapters."""
    n = item["chapter"]
    if n not in cache:
        cache[n] = _paragraphs(work, n)
    zh, en = cache[n]
    z, e = item["zh_start"], item["en_start"]
    left = "\n".join(zh[z : z + item["zh_count"]])
    right = "\n".join(en[e : e + item["en_count"]])
    if left != item["zh"] or not right or _digest(left, right) != item["digest"]:
        return None
    return {"id": item["id"], "chapter": n, "row": item["row"], "zh": left, "en": right}


def _remember(work, data, change):
    n = _number(change.get("chapter"))
    if not change.get("chapter_version"):
        raise MemoryInputError("请先刷新章节")
    storage.check_version(work, n, change["chapter_version"])
    chosen = change.get("rows")
    if not isinstance(chosen, list) or not 1 <= len(chosen) <= 40:
        raise MemoryInputError("每次请选择 1 到 40 个已校对段落")
    wanted = {_number(i, "行号", minimum=1) for i in chosen}
    zh, en = _paragraphs(work, n)
    rows = align.align_cached(
        work / f"{n}_origin.txt", work / f"{n}_translated.txt", zh, en
    )
    if max(wanted) > len(rows):
        raise MemoryInputError("选择的段落不存在")
    data["examples"] = [
        i for i in data["examples"] if i["chapter"] != n or i["row"] not in wanted
    ]
    z = e = 0
    for row, pair in enumerate(rows, 1):
        nz, ne = len(pair["zh_parts"]), len(pair["en_parts"])
        if row in wanted:
            left, right = pair["zh"], pair["en"]
            if not left or not right or not re.search("[A-Za-z]", right):
                raise MemoryInputError(f"第 {row} 行缺少中英对照，请先校对")
            if len(left) + len(right) > 1300:
                raise MemoryInputError(
                    f"第 {row} 行过长，请选中英合计不超过 1300 字的短段"
                )
            data["examples"].append(
                {
                    "id": _key(),
                    "chapter": n,
                    "row": row,
                    "zh": left,
                    "digest": _digest(left, right),
                    "zh_start": z,
                    "zh_count": nz,
                    "en_start": e,
                    "en_count": ne,
                }
            )
        z += nz
        e += ne
    storage.check_version(work, n, change["chapter_version"])


def _save_card(work, change, previous):
    raw = change.get("card")
    if not isinstance(raw, dict):
        raise MemoryInputError("记忆卡格式错误")
    # Older clients omit source on edit. Only an explicit null detaches an anchor.
    source = raw.get("source", (previous or {}).get("source"))
    if change.get("rebind") is True:
        revision = change.get("chapter_version")
        if not revision or not isinstance(source, dict):
            raise MemoryInputError("请重新载入出处章节后关联原文")
        source = bind_source(work, source.get("chapter"), source.get("quote"))
        storage.check_version(work, source["chapter"], revision)
    card = validate_card({**raw, "source": source})
    if not card_valid(work, card, {}):
        raise storage.Conflict("原文依据已变化，请核对信息并重新关联原文")
    return card


@storage.locked()
def update(work: Path, change: dict) -> dict:
    data = load(work)
    if change.get("version") != data["version"]:
        raise storage.Conflict("作品记忆已更新，请刷新后重试")
    action, key = change.get("action"), change.get("id")
    if action == "remember":
        _remember(work, data, change)
    elif action in ("delete", "save", "forget"):
        items = data["examples" if action == "forget" else "cards"]
        previous = next((item for item in items if item["id"] == key), None)
        if (action != "save" or key) and not previous:
            raise storage.Conflict("这条记录已不存在，请刷新")
        if previous:
            items.remove(previous)
        if action == "save":
            card = _save_card(work, change, previous)
            if any(
                c["name"] == card["name"] and c["chapter"] == card["chapter"]
                for c in items
            ):
                raise MemoryInputError(
                    "同名记录在该章已有版本，请编辑原记录或更改生效章"
                )
            items.append({**card, "id": key or _key()})
    else:
        raise MemoryInputError("未知的记忆操作")
    if len(data["cards"]) > MAX_CARDS or len(data["examples"]) > MAX_EXAMPLES:
        raise MemoryInputError("作品记忆已满，请先清理不再使用的记录")
    data.pop("version")
    path = work / FILE
    storage.backup(path)
    text.write_text_atomic(str(path), json.dumps(data, ensure_ascii=False), mode=0o600)
    return load(work)


def _latest(data, chapter, *, ambiguous=None):
    latest = {}
    for item in data["cards"]:
        if item["chapter"] <= chapter and (
            item["name"] not in latest
            or latest[item["name"]]["chapter"] < item["chapter"]
        ):
            latest[item["name"]] = item
    # Keep ambiguous forms in the editor, not in either character's retrieval group.
    counts = Counter(alias for card in latest.values() for alias in names(card))
    if ambiguous is not None:
        ambiguous.update(name for name, count in counts.items() if count > 1)
    return [
        {**card, "aliases": [alias for alias in card["aliases"] if counts[alias] == 1]}
        for card in latest.values()
    ]


def current(data, chapter, work=None, *, source=None):
    """Validate after version and alias resolution so stale cards cannot revive older facts."""
    cards = _latest(data, chapter)
    if source is not None:
        cards = matched(cards, source)
    cache = {}
    return [card for card in cards if card_valid(work, card, cache)]


def names(card):
    return (card["name"], *card["aliases"])


def matched(cards, source):
    return [card for card in cards if any(n in source for n in names(card))]


@dataclass
class Selection:
    cards: list = field(default_factory=list)
    examples: list = field(default_factory=list)
    facts: list = field(default_factory=list)
    block: str = ""
    tone_conflict: bool = False
    planning: list = field(default_factory=list)
    protected: bool = False
    positions: tuple | None = None
    omitted_rules: int = 0


def select(
    work: Path,
    number: int,
    source: str,
    nearby="",
    *,
    data=None,
    positions=None,
    enabled=True,
    term_plans=None,
):
    """Newest applicable character state and verified, past-only parallel examples."""
    from . import planning

    vocabulary = planned_context.terms(work, number, source, term_plans)
    characters = planning.active(work)
    # With memory off, only consult cards and story aliases locally if a
    # character plan could still change whether future context is allowed.
    if not enabled and (
        vocabulary.protected
        or not any(
            planned_context.requires_protection(item, number) for item in characters
        )
    ):
        return Selection(positions=positions, protected=bool(vocabulary.protected))
    if data is None:
        data = load(work)
    result = Selection(positions=positions)
    # Keep all other names for example exclusion, but only read evidence from
    # referenced chapters. Avoid re-reading an entire novel for every paragraph.
    ambiguous = set()
    latest = _latest(data, number, ambiguous=ambiguous)
    cache = {}
    active = [
        card
        for card in matched(latest, source + "\n" + nearby)
        if card_valid(work, card, cache)
    ]
    facts = story.select(work, number, source, nearby, active, ambiguous=ambiguous)
    plan = planned_context.select(
        work, number, source, nearby, positions, active, facts, ambiguous, characters
    )
    plan.rules.extend(vocabulary.rules)
    plan.protected.update(vocabulary.protected)
    result.protected = bool(plan.protected)
    if not enabled:
        return result
    focus = matched(active, source)
    others = [c for c in matched(active, nearby) if c not in focus] if nearby else []
    if (
        not focus
        and not others
        and not data["examples"]
        and not facts
        and not plan.rules
    ):
        return result
    intro = "<book_memory>\n"
    ending = "\n</book_memory>"
    lines = []
    length = len(intro) + len(ending)

    def add(record, cap):
        nonlocal length
        line = html.escape(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")), quote=False
        )
        if length + len(line) + 1 > cap:
            return False
        length += len(line) + 1
        lines.append(line)
        return True

    def importance(c):
        return (sum(source.count(k) for k in names(c)), c["chapter"])

    for rule in plan.rules:
        if add({"翻译规划": rule}, MAX_BLOCK):
            result.planning.append(rule)
        else:
            result.omitted_rules += 1

    hidden = {n for n in plan.protected if n not in source and n not in nearby}
    for card in sorted(focus, key=importance, reverse=True) + others[:3]:
        if plan.protected.intersection(names(card)) or any(
            n in card["facts"] or n in card["voice"] for n in hidden
        ):
            continue
        fields = {
            "名称": card["name"],
            "自第几章生效": card["chapter"],
            "别名": card["aliases"],
            "代词": card["pronouns"],
            "身份与设定": card["facts"],
            "说话习惯": card["voice"],
        }
        if add({k: v for k, v in fields.items() if v}, 2800):
            result.cards.append(card)
        if len(result.cards) == 10:
            break

    for item in facts:
        # An earlier fact can have been recalled via the same hidden alias as
        # a suppressed card. Its original date does not make the link public.
        if plan.protected.intersection((item["subject"], item["object"])) or any(
            n in item["value"] for n in hidden
        ):
            continue
        if add(story.prompt_record(item), 3800):
            result.facts.append(item)

    terms = signals.phrases(source)
    cues = signals.speech_cues(source)
    other_people = {
        name
        for card in latest
        if card["kind"] == "character" and card not in result.cards
        for name in names(card)
    }
    tone = set(signals.tones(source))
    scene = styles.scene(source)
    ranked = []
    for item in data["examples"]:
        if item["chapter"] >= number:
            continue
        zh = item["zh"]
        if any(name in zh for name in plan.protected):
            continue
        direct = any(n in zh for card in result.cards for n in names(card))
        if not direct and any(name in zh for name in other_people):
            continue
        earlier = signals.speech_cues(zh) if cues else {}
        repeated = cues.keys() & earlier.keys()
        if any(
            signals.opposite(before, now)
            for quote in repeated
            for _, before in earlier[quote]
            for _, now in cues[quote]
        ):
            result.tone_conflict = True
            continue
        same_tone = len(tone.intersection(signals.tones(zh)))
        overlap = signals.cosine(terms, signals.phrases(zh))
        if (
            not direct
            and not repeated
            and not same_tone
            and overlap < 0.12
            and zh not in source
        ):
            continue
        if not direct and not repeated and styles.scene(zh) != scene and overlap < 0.2:
            continue
        score = (
            3 * direct
            + 3 * bool(repeated)
            + 2 * (zh in source)
            + min(2, same_tone)
            + 4 * overlap
            + (styles.scene(zh) == scene)
        )
        ranked.append((score, item))
    used, cache = set(), {}
    for _, item in sorted(
        ranked, key=lambda pair: (pair[0], pair[1]["chapter"]), reverse=True
    ):
        if item["zh"] in used or (len(cache) >= 32 and item["chapter"] not in cache):
            continue
        pair = example(work, item, cache)
        if pair and add(
            {
                "已校译例": [pair["chapter"], pair["row"]],
                "原句": pair["zh"],
                "英文": pair["en"],
            },
            MAX_BLOCK,
        ):
            used.add(item["zh"])
            result.examples.append(pair)
        if len(result.examples) >= 3:
            break
    if lines:
        result.block = intro + "\n".join(lines) + ending
    return result
