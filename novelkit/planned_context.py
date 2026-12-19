"""Project only approved, applicable translation directions into a request.

The planning agent and editor can see the whole manuscript. The translation
model must never receive their explanations, evidence or hidden alias map.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from . import align, story


@dataclass
class Guidance:
    rules: list[dict] = field(default_factory=list)
    protected: set[str] = field(default_factory=set)


def terms(work, number, source, records=None):
    """Use the same approved snapshot as the glossary, including its manual locks."""
    if records is None:
        from . import planning

        records = planning.active(work, kind="term")
    result = Guidance()
    for item in records:
        name = item["entity"]
        if name not in source:
            continue
        if number < item["revealed_at"]:
            result.protected.add(name)
        for rule in item["rules"]:
            if number < rule["start"] or (
                rule["end"] is not None and number > rule["end"]
            ):
                continue
            row = {
                "entity": name,
                "instruction": f"译作 {rule['translation']}。" + rule["instruction"],
            }
            if item["context"]:
                row["scene"] = item["context"]
            result.rules.append(row)
    return result


def positions(rows, selected):
    """Translate aligned row numbers (including gaps/merges) to original paragraphs."""
    wanted = set(selected)
    result = []
    paragraph = 0
    for n, row in enumerate(rows, 1):
        parts = row["zh_parts"]
        for offset, _ in enumerate(parts, 1):
            paragraph += 1
            if n in wanted:
                result.append((paragraph, n, offset if len(parts) > 1 else 0))
    return tuple(result)


def _ranges(indices):
    result = []
    for index in indices:
        if result and index == result[-1][1] + 1:
            result[-1][1] = index
        else:
            result.append([index, index])
    return "、".join(str(a) if a == b else f"{a}～{b}" for a, b in result)


def _scope(rule, number, locations, parts, source):
    """Project chapter-boundary paragraph ranges onto the rows actually requested."""
    first = rule.get("start_paragraph") if number == rule["start"] else None
    last = rule.get("end_paragraph") if number == rule.get("end") else None
    if not first and not last:
        return "", source
    rows = [
        (loc, text)
        for loc, text in zip(locations, parts)
        if (not first or loc[0] >= first) and (not last or loc[0] <= last)
    ]
    if not rows:
        return "", ""
    matched, lines = zip(*rows)
    text = "\n".join(lines)
    if not matched[0][1]:
        return "第 " + _ranges(p for p, _, _ in matched) + " 段", text
    if any(part for _, _, part in matched):
        return "、".join(
            f"第 {row} 行" + (f"内第 {part} 段" if part else "")
            for _, row, part in matched
        ), text
    return "第 " + _ranges(row for _, row, _ in matched) + " 行", text


def requires_protection(item, number):
    """A reveal can happen later in the book or within this chapter."""
    return number < item["revealed_at"] or any(
        (rule["start"] == number and rule.get("start_paragraph"))
        or (rule.get("end") == number and rule.get("end_paragraph"))
        for rule in item["rules"]
    )


def select(work, number, source, nearby, locations, cards, facts, ambiguous, records):
    result = Guidance()
    if not records:
        return result
    with story._database(work) as db:
        viewpoint = story._settings(db)["viewpoint"]
    parts = align.split_paragraphs(source)
    if locations is None:
        locations = tuple((pos, 0, 0) for pos, _ in enumerate(parts, 1))
    aliases = defaultdict(set)
    for card in cards:
        aliases[card["name"]].update(card["aliases"])
    for fact in facts:
        if fact["kind"] == "alias":
            aliases[fact["subject"]].add(fact["object"])
    owners = defaultdict(set)
    for name, others in aliases.items():
        for form in {name, *others}:
            owners[form].add(name)
    for item in records:
        for form in (item["entity"], *item.get("aliases", [])):
            owners[form].add(item["entity"])
    seen = set()
    for item in records:
        entity = item["entity"]
        forms = (aliases[entity] | set(item.get("aliases", []))) - {entity}
        names = [entity] + sorted(
            (
                alias
                for alias in forms
                if alias not in ambiguous and len(owners[alias]) == 1
            ),
            key=lambda s: (-len(s), s),
        )
        # Use the spelling in the passage. Even saying that two present names
        # refer to the same character could give away a future discovery.
        matches = [name for name in names if name in source]
        if not matches:
            matches = [name for name in names if name in nearby]
        if not matches:
            continue
        if requires_protection(item, number):
            result.protected.update(names)
        for rule in item["rules"]:
            if (
                number < rule["start"]
                or (rule.get("end") is not None and number > rule["end"])
                or (rule.get("viewpoint") and rule["viewpoint"] != viewpoint)
            ):
                continue
            label, text = _scope(rule, number, locations, parts, source)
            if not text:
                continue
            for name in matches:
                if name not in text and name not in nearby:
                    continue
                token = name, rule["instruction"], rule.get("scene"), label
                if token in seen:
                    continue
                seen.add(token)
                row = {"entity": name, "instruction": rule["instruction"]}
                if rule.get("scene"):
                    row["scene"] = rule["scene"]
                if label:
                    row["paragraphs"] = label
                result.rules.append(row)
    # A plan can itself use a pseudonym. Protect the corresponding card/fact
    # owner for this request without learning a new alias or following chains.
    protected = result.protected.copy()
    for owner, others in aliases.items():
        if protected.intersection(others):
            result.protected.update({owner, *others})
    return result
