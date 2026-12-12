"""Lightweight bilingual cues. Hints for retrieval, never assertions about a character."""

from __future__ import annotations

import math
import re

_QUOTED = re.compile(
    r'^[“"‘「『—]|[:：]\s*[“"‘「『]|[“「『][^\n”」』]+[”」』]|"[^"\n]+"'
)
_TONES = {
    "安抚": r"别怕|别慌|放心|轻声|柔声|放轻|安慰|哄着|别担心|\b(?:sooth\w*|gently|softly|reassur\w*|calm down|steady now|don['’]t (?:worry|panic)|it['’]s okay)\b",
    "讥讽": r"冷笑|嘲讽|阴阳怪气|讥笑|挖苦|嗤笑|嘲弄|讽刺|\b(?:sneer\w*|sarcas\w*|mock\w*|scoff\w*|dryly|yeah,? right)\b",
    "强硬": r"咬牙|牙缝|厉声|吼道|喝道|斥道|闭嘴|滚开|你敢|只说一遍|只说这|警告|\b(?:snarled|snapped|roared|barked|clenched teeth|shut up|get out|hands off)\b",
    "迟疑": r"恐怕|怕是|大概|也许|或许|说不定|似乎|好像|犹豫|迟疑|吞吞吐吐|\b(?:might|probably|perhaps|maybe|hesitat\w*|seem\w*|unsure)\b",
    "亲昵": r"亲爱|宝贝儿|撒娇|宠溺|亲昵|笑眯眯|打趣|调侃|\b(?:darling|sweetheart|honey|teas\w*|affectionately)\b",
    "敬意": r"您|前辈|鞠躬|恭敬|拱手|感谢|多谢|\b(?:sir|madam|your grace|your majesty|respectfully|bowed)\b",
    "掩饰": r"嘴硬|才不|才没|偏过脸|扭过头|别过脸|装作|若无其事|\b(?:pretend\w*|looked away|turned away|as if nothing)\b",
}
_TONES = {k: re.compile(v, re.IGNORECASE) for k, v in _TONES.items()}
_SPOKEN = re.compile(r'[“「『"]([^”」』"\n]{1,160})[”」』"]')
_WARM = {"安抚", "亲昵", "敬意"}
_COLD = {"讥讽", "强硬"}


def dialogue(line: str) -> bool:
    return bool(_QUOTED.search(line.strip()))


def tones(value: str) -> list[str]:
    """Rank cues by number of matches, retaining mixed emotions."""
    return [
        label
        for count, label in sorted(
            ((sum(1 for _ in p.finditer(value)), name) for name, p in _TONES.items()),
            key=lambda pair: -pair[0],
        )
        if count
    ]


def speech_cues(source: str) -> dict:
    """Use the action around a line before taking reassuring words at face value."""
    by_quote = {}
    for n, line in enumerate((x for x in source.splitlines() if x.strip()), 1):
        if match := re.match(r"^\[(\d{1,8})\]\s+", line):
            n = int(match[1])
        quotes = _SPOKEN.findall(line)
        if not quotes:
            continue
        outside = tones(_SPOKEN.sub(" ", line))
        for quote in quotes:
            key = quote.strip(" \t。！!？?，,、…")
            if 2 <= len(key) <= 60:
                by_quote.setdefault(key, []).append((n, outside or tones(quote)))
    return by_quote


def _pole(labels):
    cues = set(labels)
    return int(bool(cues & _WARM)) - int(bool(cues & _COLD))


def opposite(first, second):
    """Only suppress an example on clear opposing cues. Let the model interpret ambiguity."""
    return _pole(first) * _pole(second) < 0


def contrast(turns):
    """Find the first contrasting pair in reading order, even in a long refrain."""
    seen = {}
    for n, labels in turns:
        side = _pole(labels)
        if side:
            if -side in seen:
                return seen[-side], (n, labels)
            seen.setdefault(side, (n, labels))
    return ()


def phrases(value: str) -> set[str]:
    """Content-bearing bigrams for a short query or approved source passage."""
    return {
        run[i : i + 2]
        for run in re.findall(r"[\u3400-\u9fff]+", value)
        for i in range(len(run) - 1)
        if run[i] not in "的了是着"
    }


def cosine(a: set, b: set) -> float:
    return len(a & b) / math.sqrt(len(a) * len(b)) if a and b else 0.0
