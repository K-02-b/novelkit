"""Local review of the story timeline. All suggestions require human action."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

_LAST = 999999999
_STATES = {
    "identity": "身份",
    "relationship": "关系",
    "setting": "设定",
    "voice": "说话方式",
}


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    value: str
    viewers: tuple = ()
    key: str = ""  # Manual cards can be witnesses, never targets of story actions.


def _collisions(spans, candidates=None):
    """Find every story span that overlaps a different value, without a pairwise scan.

    Sweep by query end. Eligible candidates have started by then. For each audience
    only the two furthest ends with distinct values matter, since at most one of
    them can share the query's value. None indexes all spans, "" only public ones.
    """
    if candidates is None:
        if len(spans) < 2:
            return []
        candidates = spans
    starts = sorted(candidates, key=lambda s: s.start)
    leaders = defaultdict(dict)
    cursor = 0
    matches = []
    for query in sorted(spans, key=lambda s: s.end):
        if not query.key:
            continue
        while cursor < len(starts) and starts[cursor].start <= query.end:
            row = starts[cursor]
            cursor += 1
            for audience in (None, *(row.viewers or ("",))):
                best = leaders[audience]
                best[row.value] = max(best.get(row.value, -1), row.end)
                if len(best) > 2:
                    del best[min(best, key=best.get)]
        audiences = ("", *query.viewers) if query.viewers else (None,)
        if any(
            value != query.value and end >= query.start
            for audience in audiences
            for value, end in leaders[audience].items()
        ):
            matches.append(query.key)
    return matches


def _preference_conflicts(by_subject):
    """Global guidance may compete with any person-specific rule."""
    ids = [key for spans in by_subject.values() for key in _collisions(spans)]
    public = by_subject.get("")
    if public and len(by_subject) > 1:
        scoped = [s for name, rows in by_subject.items() if name for s in rows]
        ids.extend(_collisions(public, scoped))
        ids.extend(_collisions(scoped, public))
    return list(dict.fromkeys(ids))


def _card_aliases(cards, aliases):
    """Each manual version fully supersedes the previous snapshot of that name."""
    if not aliases:
        return
    snapshots = defaultdict(list)
    for card in cards:
        snapshots[card["name"]].append(card)
    for name, versions in snapshots.items():
        end = _LAST
        for card in sorted(versions, key=lambda c: c["chapter"], reverse=True):
            if not card.get("stale"):
                for alias in (name, *card["aliases"]):
                    if alias in aliases:
                        aliases[alias].append(_Span(card["chapter"], end, name))
            end = card["chapter"] - 1


def _duplicates(spans):
    """Keep separate runs when a role disappears and later returns."""
    ids, end, value = [], -1, None
    for span in sorted(spans, key=lambda s: s.start):
        if span.start > end or span.value != value:
            if len(ids) > 1:
                yield ids
            ids, end, value = [], -1, span.value
        ids.append(span.key)
        end = max(end, span.end)
    if len(ids) > 1:
        yield ids


def _issue(kind, ids, message):
    return {"kind": kind, "ids": ids, "message": message}


def audit(items, cards):
    """Return review suggestions in priority order, never changing a record."""
    issues = []
    aliases = defaultdict(list)
    states = defaultdict(list)
    edits = defaultdict(lambda: defaultdict(list))
    repeated = defaultdict(list)
    # A linked change or closure ends its predecessor for that audience.
    # Additional citations share the state they prove, not a second claim.
    successors = {}
    for change in items:
        if (
            change["status"] == "approved"
            and change.get("target_id")
            and change.get("operation") != "merge"
            and not change.get("stale")
        ):
            key = change["target_id"], tuple(sorted(change["known_by"]))
            successors[key] = min(successors.get(key, _LAST), change["revealed"] - 1)
    for item in items:
        if item["status"] == "rejected":
            continue
        subject, obj = item["subject"], item["object"]
        kind, key = item["kind"], item["id"]
        if item.get("stale"):
            if kind == "preference":
                message = f"「{item['before']}」的校改样本已变化，请重新核对偏好。"
            else:
                place = f"第 {item['chapter']} 章第 {item['paragraph']} 段"
                message = f"{subject}在{place}的原文依据已变化，请重新绑定引文。"
            issues.append(_issue("stale", [key], message))
            continue

        if item.get("operation") in ("merge", "archive"):
            continue
        viewers = tuple(sorted(item["known_by"]))
        start = item["revealed"]
        end = min(
            item["until"] if item["until"] is not None else _LAST,
            successors.get((key, viewers), _LAST),
        )
        if end < start:
            continue
        value = " ".join(item["value"].split()).rstrip("。")
        group = (kind, subject, obj, item.get("topic", ""))
        if kind == "alias":
            aliases[obj].append(_Span(start, end, subject, viewers, key))
        elif kind in _STATES:
            # An open snapshot is normally superseded when the next one starts.
            # Flag differing versions only on a tie or an explicit overlap.
            last = start if item["until"] is None else end
            states[group].append(_Span(start, last, value, viewers, key))
        elif kind == "preference":
            before = " ".join(item["before"].split()).casefold()
            group = (kind, subject, before)
            value = item["after"].casefold()
            edits[before][subject].append(_Span(start, end, value, viewers, key))
        elif kind == "event":
            # Recurring actions in separate scenes need separate evidence.
            group += (item["chapter"], item["paragraph"], item["quote"])
        repeated[group, viewers].append(_Span(start, end, value, viewers, key))

    _card_aliases(cards, aliases)
    for alias, spans in aliases.items():
        if ids := _collisions(spans):
            message = (
                f"「{alias}」在同一时期指向不同人物。请核对本书记忆卡和别名的有效章节。"
            )
            issues.append(_issue("alias", ids, message))
    for (kind, subject, obj, _), spans in states.items():
        if ids := _collisions(spans):
            label = f"{subject}与{obj}" if obj else subject
            message = f"{label}的{_STATES[kind]}有多种描述同时生效。请核对引文，合并或错开章节。"
            issues.append(_issue("conflict", ids, message))
    for before, by_subject in edits.items():
        if ids := _preference_conflicts(by_subject):
            message = f"「{before}」有不同改法，请按人物或场景限定用法。"
            issues.append(_issue("preference", ids, message))
    for (group, _), spans in repeated.items():
        if len(spans) < 2:
            continue
        kind, subject, obj = group[:3]
        for ids in _duplicates(spans):
            label = subject or "翻译偏好"
            if kind == "relationship":
                label += f"与{obj}的关系"
            message = f"{label}有 {len(ids)} 条重复记录，请保留可靠依据，忽略多余草稿。"
            issues.append(_issue("duplicate", ids, message))
    return issues
