"""Group selected drafts by timeline without expanding authority or reading ahead."""

from __future__ import annotations

from collections import defaultdict, deque

from . import story

HISTORY = 4


def arrange(chapter, size):
    """Keep a node together where possible without increasing the quoted batch count."""
    groups = defaultdict(deque)
    for row in chapter:
        groups[row["node_id"]].append(row)
    # Prefer a whole node that fits. Split a long timeline in source order,
    # handing the next batch the approved history of the preceding batch.
    queues = defaultdict(deque)
    for group in groups.values():
        queues[min(size, len(group))].append(group)
    left = len(chapter)
    while left:
        batch = []
        while len(batch) < size and left:
            room = size - len(batch)
            fit = next((n for n in range(room, 0, -1) if queues[n]), None)
            if fit is None:
                fit = next(n for n in range(size, room, -1) if queues[n])
            group = queues[fit].popleft()
            count = min(room, len(group))
            batch.extend(group.popleft() for _ in range(count))
            left -= count
            if group:
                queues[min(size, len(group))].appendleft(group)
        yield sorted(batch, key=lambda r: (r["paragraph"], r["id"]))


def timelines(work, batch, approved, active, sources, cache):
    """Only current or historical public states, never another unselected draft."""
    selected = {r["node_id"] for r in batch}
    current = {r["id"] for r in active}
    result = defaultdict(list)
    for row in reversed(approved):
        node = row["node_id"]
        if (
            node not in selected
            or row["operation"] == "merge"
            or row["known_by"]
            or row["known_from"] is not None
            or len(result[node]) >= HISTORY
            or not story._fresh(work, row, cache)
        ):
            continue
        sources[row["id"]] = row
        result[node].append(
            {
                **{
                    k: row[k]
                    for k in (
                        "id",
                        "chapter",
                        "paragraph",
                        "revealed",
                        "until",
                        "operation",
                        "value",
                        "quote",
                    )
                },
                "active": row["id"] in current,
            }
        )
    for versions in result.values():
        versions.reverse()
    return result


def grouped(items, contexts):
    """Ship each history just once. Only draft_ids are decision targets."""
    nodes = {}
    for row in items:
        key = row["id"]
        node = nodes.setdefault(
            row["node_id"],
            {"draft_ids": [], "history": contexts[key].get("history", [])},
        )
        node["draft_ids"].append(key)
    return list(nodes.values())
