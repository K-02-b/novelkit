"""Bounded original-paragraph windows for story review."""

from __future__ import annotations

import re

DEFAULT_RADIUS = 5
MAX_RADIUS = 20
MAX_OFFSET = 999999999
MAX_RESULT = 3600


# Only formatting and record boundaries matter. Field names and values are
# supplied verbatim and may be unique to this book.
_BRACKETS = {"【": "】", "[": "]", "〖": "〗", "〔": "〕"}
_SPLIT = re.compile(r"[:：=＝]|[—－]{1,2}|--")
_HEADING = re.compile(
    r"(?:(?:玩家|角色|人物|个人|属性|宠物|装备|物品|道具|技能)?(?:面板|档案|资料|属性面板|信息卡|说明))"
)
_OWNER = re.compile(
    r"姓名|名称|编号|(?:玩家|角色|人物|用户|技能|装备|物品|道具|宠物)?(?:id|名|名称|编号)|玩家"
)
_PLAYER = re.compile(r"姓名|玩家|(?:玩家|角色|人物|用户)(?:id|名|名称|编号)")


def _field(line):
    """Recognize a heading or key-value row. A bare value proves no identity."""
    line = line.strip()
    end = _BRACKETS.get(line[:1])
    if end:
        label, separator, value = line[1:].partition(end)
        if not separator:
            return None
        if value.strip():
            # Both 【职业：圣剑士】 and 【职业】圣剑士 are common.
            line = label.rstrip("：:") + ":" + value
        else:
            line = label
    parts = _SPLIT.split(line, maxsplit=1)
    key = "".join(parts[0].split()).casefold()
    if not 1 <= len(key) <= 24 or not key.isidentifier():
        return None
    if not end and key.endswith(("说", "说着", "说道", "问道", "答道", "喊道", "笑道")):
        return None
    if len(parts) == 1 or not parts[1].strip():
        return ("", True, "") if _HEADING.fullmatch(key) else None
    return key, bool(end or _OWNER.fullmatch(key)), parts[1].strip()


def panel_bounds(lines, center):
    """Find one contiguous record and exclude the next, even without blank lines."""
    anchor = _field(lines[center])
    if not anchor:
        return None
    span = 2 * MAX_RADIUS + 1
    first = center
    while first > max(0, center - span) and _field(lines[first - 1]):
        first -= 1
    marked = False
    seen = set()
    stop = first
    while stop < min(len(lines), center + span + 1):
        field = _field(lines[stop])
        if not field:
            break
        key, labeled, _ = field
        # A new heading, a second identity line, or a repeated field
        # indicates the start of another record. A heading may precede an ID.
        if seen and (
            not key or key in seen or (_OWNER.fullmatch(key) and seen != {""})
        ):
            if stop > center:
                break
            first = stop
            seen.clear()
            marked = False
        seen.add(key)
        marked |= labeled
        stop += 1
    if not marked or (stop - first < 2 and not _OWNER.fullmatch(anchor[0])):
        return None
    # Very large records can still be paged using an explicit offset.
    if stop - first > span:
        first = min(max(first, center - MAX_RADIUS), stop - span)
        stop = first + span
        return first, stop, True
    return first, stop, False


def player_label(line):
    field = _field(line)
    return bool(field and _PLAYER.fullmatch(field[0]))


def panel_player(lines, center):
    """Identify the player explicitly named by this block, even on a field row."""
    if not 0 <= center < len(lines):
        return None
    bounds = panel_bounds(lines, center)
    if not bounds:
        return None
    first, stop, _ = bounds
    # A player identifier can be the first field or follow a heading.
    # Never infer ownership from an unlabelled fragment or a skill/item card.
    for pos in range(first, min(first + 2, stop)):
        key, _, value = _field(lines[pos])
        if key:
            return value.casefold() if _PLAYER.fullmatch(key) else None
    return None


def windows(lines, item, radius, offset):
    """Try successively shorter excerpts without changing paragraph coordinates.

    Offsets always refer to the selected draft, even for the second page.
    The quoted text stays whole whenever the draft is in the requested range.
    """
    anchor = item["paragraph"] - 1
    center = anchor + offset
    if not 0 <= center < len(lines):
        return
    panel = (
        panel_bounds(lines, center) if radius == DEFAULT_RADIUS and not offset else None
    )
    if panel:
        first, stop, partial = panel
    else:
        first, stop = max(center - radius, 0), min(center + radius + 1, len(lines))
        partial = False
    quote = item["quote"]
    at = lines[anchor].index(quote)
    chapter = item["chapter"]
    widths = (240, 120, 60, 24, 12)
    if panel:
        widths = (MAX_RESULT, *widths)
    for width in widths:
        rows = []
        clipped = partial
        for pos in range(first, stop):
            line = lines[pos]
            if pos == anchor:
                excerpt = line[max(0, at - width) : at + len(quote) + width]
            elif pos < center:
                excerpt = line[-width:]
            else:
                excerpt = line[:width]
            clipped |= len(excerpt) < len(line)
            rows.append({"chapter": chapter, "paragraph": pos + 1, "text": excerpt})
        index = center - first
        yield {
            **({"panel": {"start": first + 1, "end": stop}} if panel else {}),
            "id": item["id"],
            "chapter": chapter,
            "paragraph": center + 1,
            "before": rows[index - 1]["text"] if center > first else "",
            "text": rows[index]["text"],
            "after": rows[index + 1]["text"] if center + 1 < stop else "",
            "passages": rows,
            "truncated": clipped,
        }
