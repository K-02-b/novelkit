"""Bounded original-paragraph windows for story review."""

from __future__ import annotations

DEFAULT_RADIUS = 5
MAX_RADIUS = 20
MAX_OFFSET = 999999999
MAX_RESULT = 3600


def windows(lines, item, radius, offset):
    """Try successively shorter excerpts without changing paragraph coordinates.

    Offsets always refer to the selected draft, even for the second page.
    The quoted text stays whole whenever the draft is in the requested range.
    """
    anchor = item["paragraph"] - 1
    center = anchor + offset
    if not 0 <= center < len(lines):
        return
    first, stop = max(center - radius, 0), min(center + radius + 1, len(lines))
    quote = item["quote"]
    at = lines[anchor].index(quote)
    chapter = item["chapter"]
    for width in (240, 120, 60, 24, 12):
        rows = []
        clipped = False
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
            "id": item["id"],
            "chapter": chapter,
            "paragraph": center + 1,
            "before": rows[index - 1]["text"] if center > first else "",
            "text": rows[index]["text"],
            "after": rows[index + 1]["text"] if center + 1 < stop else "",
            "passages": rows,
            "truncated": clipped,
        }
