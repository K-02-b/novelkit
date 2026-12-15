"""Opt-in learning from manual edits. No model calls or direct prompt writes.

Keep short phrase pairs and hashes, never whole chapter snapshots. Two distinct
translated paragraphs must still contain the edited text at proposal time.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

from . import align, storage, story, text

FILE = ".preference-edits.json"
LIMIT = 500
_WORD = re.compile(r"[A-Za-z]+(?:[-'’][A-Za-z]+)*")
_PROTECTED = {"not", "no", "never", "nothing", "nobody", "none", "neither", "nor"}
_PRONOUNS = {
    "he",
    "she",
    "they",
    "him",
    "her",
    "them",
    "his",
    "their",
    "hers",
    "theirs",
}


def _change(old: str, new: str) -> tuple[str, str, int] | None:
    """One short contiguous replacement. Keep a neighbour for pure deletions."""
    if old == new or max(len(old), len(new)) > 2000:
        return None
    a, b = list(_WORD.finditer(old)), list(_WORD.finditer(new))
    if not a or not b:
        return None
    left = 0
    while left < min(len(a), len(b)) and a[left][0] == b[left][0]:
        left += 1
    i, j = len(a), len(b)
    while i > left and j > left and a[i - 1][0] == b[j - 1][0]:
        i -= 1
        j -= 1
    if i == j == left:
        return None
    if i == left or j == left:
        # "sneered coldly" → "sneered", "Fellow Daoist" → "Daoist".
        extra = (b if i == left else a)[left][0]
        if left and (
            i == len(a)
            or (
                extra.lower().endswith("ly")
                and a[left - 1][0].lower().endswith(("ed", "ing"))
            )
        ):
            left -= 1
        else:
            i += 1
            j += 1
    if max(i - left, j - left) > 6:
        return None
    before = old[a[left].start() : a[i - 1].end()]
    after = new[b[left].start() : b[j - 1].end()]
    if max(len(before), len(after)) > 100 or before.lower() == after.lower():
        return None
    # Don't generalize changed punctuation, numbers, negation or gender corrections.
    if (
        old[: a[left].start()] != new[: b[left].start()]
        or old[a[i - 1].end() :] != new[b[j - 1].end() :]
    ):
        return None
    if any(_WORD.sub("", phrase).strip(" ") for phrase in (before, after)):
        return None
    words = set((before + " " + after).lower().replace("’", "'").split())
    if (
        words <= _PRONOUNS
        or words & _PROTECTED
        or any(w.endswith("n't") for w in words)
    ):
        return None
    return before, after, b[left].start()


def _digest(line: str) -> str:
    return hashlib.sha256(line.encode()).hexdigest()


def _load(path: Path) -> list:
    if path.is_symlink():
        raise ValueError("偏好记录不能是符号链接")
    try:
        samples = json.loads(path.read_bytes())
    except FileNotFoundError:
        return []
    if not isinstance(samples, list) or len(samples) > LIMIT:
        raise ValueError("偏好记录格式错误")
    locations = set()
    for sample in samples:
        if (
            type(sample["chapter"]) is not int
            or not 0 <= sample["chapter"] <= 999999999
            or type(sample["paragraph"]) is not int
            or sample["paragraph"] < 1
            or type(sample["start"]) is not int
            or not 0 <= sample["start"] < 2000
            or not re.fullmatch("[a-f0-9]{64}", sample["digest"])
            or not all(
                isinstance(sample[k], str) and 0 < len(sample[k]) <= 100
                for k in ("before", "after")
            )
            or (sample["chapter"], sample["paragraph"]) in locations
        ):
            raise ValueError("偏好样本格式错误")
        locations.add((sample["chapter"], sample["paragraph"]))
    return samples


def _pair(sample):
    return sample["before"].lower(), sample["after"].lower()


def _draft(work, samples, cache):
    valid = []
    for sample in reversed(samples):
        n, p = sample["chapter"], sample["paragraph"]
        if n not in cache:
            path = work / f"{n}_translated.txt"
            if path.is_symlink() or not path.is_file():
                continue
            cache[n] = align.split_paragraphs(path.read_text(encoding="utf-8"))
        lines = cache[n]
        if (
            p <= len(lines)
            and _digest(lines[p - 1]) == sample["digest"]
            and lines[p - 1].startswith(sample["after"], sample["start"])
        ):
            valid.append(sample)
            if len(valid) == 5:
                break
    if len(valid) < 2:
        return None
    valid.sort(key=lambda s: (s["chapter"], s["paragraph"]))
    ref = valid[-1]
    old, new = ref["before"], ref["after"]
    line = cache[ref["chapter"]][ref["paragraph"] - 1]
    start = max(0, ref["start"] - 70)
    return {
        "kind": "preference",
        "subject": "",
        "object": "",
        "value": f"语境相符时，优先用 “{new}” 表达 “{old}” 的意思。保留原意、语气和既定译名。",
        "before": old,
        "after": new,
        "chapter": ref["chapter"],
        "paragraph": ref["paragraph"],
        "quote": line[start : start + 240],
        "samples": [
            {k: s[k] for k in ("chapter", "paragraph", "digest")} for s in valid
        ],
    }


@storage.locked()
def clear(work: Path) -> None:
    """Clear local learning samples. The reviewed story records are independent."""
    (work / FILE).unlink(missing_ok=True)


@storage.locked()
def record(work: Path, number: int, before: str, after: str) -> int:
    """Best effort after a successful edit. Never report a saved chapter as lost."""
    try:
        if not 0 <= number < 999999999 or not story.learning_enabled(work):
            return 0
        old, new = align.split_paragraphs(before), align.split_paragraphs(after)
        if not new or len(old) != len(new):
            return 0
        path = work / FILE
        history = _load(path)
        changed = set()
        edited = set()
        additions = []
        for p, (a, b) in enumerate(zip(old, new), 1):
            if a == b:
                continue
            edited.add(p)
            if len(edited) > 100:
                return 0
            if pair := _change(a, b):
                item = {
                    "chapter": number,
                    "paragraph": p,
                    "before": pair[0],
                    "after": pair[1],
                    "start": pair[2],
                    "digest": _digest(b),
                }
                additions.append(item)
                changed.add(_pair(item))
        # Keep only the latest edit per location, even after undo and redo.
        history = [
            s for s in history if s["chapter"] != number or s["paragraph"] not in edited
        ]
        if not history and not additions and not path.exists():
            return 0
        history = (history + additions)[-LIMIT:]
        drafts = []
        cache = {number: new}
        for pair in sorted(changed):
            group = [s for s in history if _pair(s) == pair]
            if len(group) >= 2 and (draft := _draft(work, group, cache)):
                drafts.append(draft)
        # Story storage owns deduplication, including previously rejected pairs.
        count = story.add_drafts(work, drafts) if drafts else 0
        text.write_text_atomic(
            str(path), json.dumps(history, ensure_ascii=False), mode=0o600
        )
        return count
    except (OSError, ValueError, TypeError, KeyError, storage.Conflict):
        logging.getLogger(__name__).warning(
            "译文已保存，无法记录偏好样本，请检查本书的记忆文件"
        )
        return 0
