"""Explainable, local review of aligned passages. Hints here never change a translation."""

from __future__ import annotations

import re

from . import align, memory, quality, text

# These are deliberately narrower than the cues for selecting a style sample.
_NEGATIVE = (
    r"\b(?:not|no|never|none|without|neither|nor|nothing|nobody|nowhere|hardly|barely|little|cannot|unable|impossible|"
    r"refus\w*|fail\w*|lack\w*|unwilling|stop\w*|avoid\w*|miss\w*)\b|n['’]t\b"
)
_CHECKS = [
    (
        r"别(?:碰|动|开|关|过来|走|去|看|叫|忘|乱|再|拿|放)",
        _NEGATIVE + r"|\b(?:leave|wait|off|stay|keep|remember|hold on)\b",
        "原文有劝阻或禁止，核对动作方向",
    ),
    (
        r"并非|从未|未曾|绝不|没有|不曾|决不|从不|严禁|禁止|没(?:能|去|哭|说|见|做|答应|带|给|来|听|看|动|答|想|错过)|不(?:能|去|来|会|肯|许|想|是)",
        _NEGATIVE,
        "原文有否定，核对是否译反",
    ),
    (
        r"怕是|恐怕|多半|大概|也许|或许|说不定|未必|似乎|兴许|八成",
        r"\b(?:perhaps|probably|maybe|might|may|must|could|apparently|evidently|possible|possibly|likely|unlikely|presumably|surely|seem\w*|appear\w*|doubt\w*|suspect\w*|wonder\w*|guess\w*|suppos\w*|reckon\w*|expect\w*|afraid|fear\w*|chance\w*|look\w*|as if|bet)\b|[?]",
        "原文留有余地，核对是否译得太肯定",
    ),
    (
        r"再度|再次|又一次|又一回|又[^。，？！；\n]{1,10}了",
        r"\b(?:again|anew|back|once more|another|one more|yet|still|repeated\w*|return\w*|resum\w*|too|also)\b",
        "核对是否保留了再次发生的意思",
    ),
    (
        r"只.{0,5}一[遍次回]",
        r"\b(?:once|twice|again|one|single|repeat\w*|last time)\b",
        "核对限定的次数是否保留，一遍指只做一次",
    ),
]
_CHECKS = [
    (re.compile(zh), re.compile(en, re.IGNORECASE), note) for zh, en, note in _CHECKS
]
_MALE = re.compile(r"\b(?:he|him|his|himself)\b", re.IGNORECASE)
_FEMALE = re.compile(r"\b(?:she|her|hers|herself)\b", re.IGNORECASE)
_SPEECH = re.compile(r'[“「『"][^”」』"\n]*[”」』"]|‘[^’\n]*’')
_LOUD = re.compile(r"\b(?:shout|yell|roar|scream|bellow)(?:s|ed|ing)?\b", re.IGNORECASE)
_QUIET = re.compile(
    r"\b(?:whisper(?:s|ed|ing)?|softly|quietly|under (?:her|his|their) breath)\b",
    re.IGNORECASE,
)
_ANGER = re.compile(r"\b(?:snarl|growl|bark|thunder)(?:s|ed|ing)?\b", re.IGNORECASE)
_MOCK = re.compile(
    r"\b(?:sneer\w*|scoff\w*|mock\w*|smirk\w*|laugh\w*|smil\w*|snort\w*)\b",
    re.IGNORECASE,
)
_ZH_COUNT = re.compile(
    r"(?<![第几数零一二两三四五六七八九十百千万])"
    r"([二两三四五六七八九]?十[一二三四五六七八九]?|[二两三四五六七八九])"
    r"(?:个)?(?:次|趟|遍|步|天|夜|年|岁|小时|分钟|秒钟?|公里|千米|米|厘米|公斤|千克|张)"
)
_DIGITS = "零一二三四五六七八九"
_SMALL = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = [
    "zero",
    "ten",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
]


def _count_hint(zh, en):
    """Explicit Chinese quantities are review cues only. Rephrasing can change units."""
    for match in _ZH_COUNT.finditer(zh):
        value = match[1].replace("两", "二")
        if "十" in value:
            left, right = value.split("十")
            number = 10 * _DIGITS.index(left or "一") + _DIGITS.index(right or "零")
        else:
            number = _DIGITS.index(value)
        if number < 20:
            word = _SMALL[number]
        else:
            word = _TENS[number // 10] + (
                r"[-\s]+" + _SMALL[number % 10] if number % 10 else ""
            )
        alternatives = {
            2: "twice|both|pair|couple|double",
            3: "thrice|triple",
            12: "dozen",
        }
        accepted = f"{number}|{word}" + (
            "|" + alternatives[number] if number in alternatives else ""
        )
        if not re.search(rf"\b(?:{accepted})\b", en, re.IGNORECASE):
            return f"核对「{match[0]}」的数量与单位"
    return ""


def _pronouns(zh, en, cards):
    if not cards:
        return ""
    # A person mentioned in direct speech may be the listener or a third party.
    zh = _SPEECH.sub(" ", zh)
    en = _SPEECH.sub(" ", en)
    people = [c for c in memory.matched(cards, zh) if c["kind"] == "character"]
    if len(people) != 1:
        return ""
    person = people[0]
    pronouns = person["pronouns"]
    mismatch = (
        pronouns == "she/her"
        and "他" not in zh
        and _MALE.search(en)
        and not _FEMALE.search(en)
    ) or (
        pronouns == "he/him"
        and "她" not in zh
        and _FEMALE.search(en)
        and not _MALE.search(en)
    )
    if mismatch:
        return f"核对代词指向，「{person['name']}」记为 {pronouns}"
    return ""


def inspect(zh, en, cards=()):
    """Return human-readable prompts, not a verdict on legitimate paraphrases."""
    if not zh:
        return ["缺少对应原文，检查段落对齐"] if en else []
    if not en:
        return ["缺少对应译文，检查是否漏译"]
    notes = []
    if re.search("冷笑|嗤笑|轻声|低声|小声|耳语|吼道|大喊|高声|咆哮", zh):
        narration = _SPEECH.sub(" ", zh)
        action = _SPEECH.sub(" ", en)
        loud, quiet = _LOUD.search(action), _QUIET.search(action)
        if (
            re.search("冷笑|嗤笑", narration)
            and (loud or _ANGER.search(action))
            and not _MOCK.search(action)
        ):
            notes.append("核对冷笑或嗤笑的动作，英文可能变成了怒斥")
        elif re.search("轻声|低声|小声|耳语", narration) and loud and not quiet:
            notes.append("原文说话很轻，核对英文是否变成了喊叫")
        elif re.search("吼道|大喊|高声|咆哮", narration) and quiet and not loud:
            notes.append("原文提高了音量，核对英文是否变成了低语")
    detail = quality.detail_risk(zh, en)
    if detail:
        notes.append(detail)
    left, right = quality.numbers(zh), quality.numbers(en)
    if left - right and right - left:
        notes.append("中英文数字不同，请核对")
    elif left - right and not detail and not quality.SPELLED_NUMBER.search(en):
        notes.append("核对原文数字是否保留")
    if (
        re.search("怕是|多半|似乎|兴许|也许|恐怕|大概|可能", zh)
        and re.search(r"\bnever\b", en, re.IGNORECASE)
        and not re.search(r"从[来未]|再也|永[远不]|绝[不无]|一辈子", zh)
    ):
        notes.append("核对 never 是否扩大了原文的否定范围")
    if re.search(r"[“「『]", zh) and len(re.findall(r'["“”]', en)) % 2:
        notes.append("核对英文对白的引号是否配对")
    elif (
        len(re.findall(r"[“「『][^”」』\n]+[”」』]", zh)) >= 2
        and len(re.findall(r'["“”]', en)) == 2
    ):
        notes.append("原文有多段引语，核对后半句是否误作旁白")
    if re.search(
        r',["”]\s+[a-zA-Z]+(?: [a-zA-Z]+)?\s+(?:stared|turned|stepped|stood|walked|took|wiped|bent|crouched|grabbed|caught|sat|pushed|pulled|snatched|closed|raised|folded|opened|put|dropped|drew|shook)\b',
        en,
        re.IGNORECASE,
    ):
        notes.append("核对引号后的动作是否应独立成句")
    if text.has_cjk(en):
        notes.append("译文含中文，核对是否需要保留")
    if hint := _count_hint(zh, en):
        notes.append(hint)
    for source, target, note in _CHECKS:
        if source.search(zh) and not target.search(en):
            notes.append(note)
    pronoun = _pronouns(zh, en, cards)
    if pronoun:
        notes.append(pronoun)
    return notes


def review_rows(rows, fixed, cards):
    """Check established names once per chapter so natural use of pronouns stays quiet."""
    body = "\n".join(row["en"] or "" for row in rows).casefold()
    if not body.strip():
        return []
    missing = {
        name: value
        for name, value in fixed.items()
        if isinstance(value, str)
        and value.strip()
        and not re.search(
            r"(?<![a-z0-9])" + re.escape(value.strip().casefold()) + r"(?![a-z0-9])",
            body,
        )
    }
    issues = []
    for i, pair in enumerate(rows, 1):
        zh, en = pair["zh"] or "", pair["en"] or ""
        left, right = pair.get("zh_parts", ()), pair.get("en_parts", ())
        if len(left) == len(right) > 1:
            # A short reply can be grouped with a longer neighbor. Do not let
            # the neighbor's negation, pronoun or quantity satisfy this line.
            reasons = [
                f"组内第 {j} 段 · {note}"
                for j, (z, e) in enumerate(zip(left, right), 1)
                for note in inspect(z, e, cards)
            ]
        else:
            reasons = inspect(zh, en, cards)
        for name in list(missing):
            if name in zh:
                reasons.append(f"全章未见固定译名「{name} → {missing.pop(name)}」")
        if reasons:
            issues.append(
                {"row": i, "reasons": reasons, "zh": zh[:160], "en": en[:260]}
            )
    return issues


def checks_for_model(source, translated, cards=()):
    """Bound line-specific review hints, always leaving judgment to the reviewer."""
    zh = align.split_paragraphs(source)
    en = align.split_paragraphs(translated)
    if len(zh) != len(en):
        return [{"check": "英文章节段数与原文不同，核对是否合并或漏译"}]
    checks = []
    for i, (left, right) in enumerate(zip(zh, en), 1):
        if notes := inspect(left, right, cards):
            checks.append({"row": i, "check": "、".join(notes[:3])})
        if len(checks) >= 12:
            break
    return checks
