"""Group selected drafts by timeline without expanding authority or reading ahead."""

from __future__ import annotations

import json
from collections import defaultdict, deque

from . import story, story_history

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
            or (len(result[node]) >= HISTORY and row["id"] not in current)
            or not story._fresh(work, row, cache)
        ):
            continue
        if len(result[node]) >= HISTORY:
            result[node].pop()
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
                        "target_id",
                        "value",
                        "quote",
                    )
                },
                "active": row["id"] in current,
            }
        )
    for versions in result.values():
        versions.sort(key=lambda r: (r["revealed"], r["chapter"], r["paragraph"]))
        if any(r["active"] for r in versions):
            continue
        # An older library may have two approvals with different values at
        # the same reveal point. Neither is a valid target; show the dispute.
        latest = [r for r in versions if r["revealed"] == versions[-1]["revealed"]]
        replaced = {r["target_id"] for r in latest}
        live = [
            r
            for r in latest
            if r["id"] not in replaced
            and (r["until"] is None or r["until"] >= batch[0]["chapter"])
        ]
        if (
            not any(r["operation"] == "archive" for r in live)
            and len({canonical(r["value"]) for r in live}) > 1
        ):
            for row in live:
                row["conflicting"] = True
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


def candidate(base, item):
    """A model can cite a candidate ID, never set a node key or a scope."""
    result = {k: base[k] for k in ("id", "value", "topic", "chapter", "paragraph")}
    if (base["chapter"], base["paragraph"]) > (item["chapter"], item["paragraph"]):
        result["merge_only"] = True
    if not story_history.public_state(base):
        result["restricted"] = True
    return result


def ordered(batch, verdicts):
    """Write an explicitly chosen same-chapter anchor before its parallel sources."""
    rows = {r["id"]: r for r in batch}

    def position(row):
        vote = verdicts[row["id"]]
        base = rows.get(vote.target)
        if (
            vote.action == "merge"
            and base
            and base["node_id"] == row["node_id"]
            and base["paragraph"] > row["paragraph"]
        ):
            return base["paragraph"], 1
        return row["paragraph"], 0

    return sorted(batch, key=position)


def canonical(value):
    return " ".join(value.split()).rstrip("。")


class Sequence:
    """Draft-local state. The database revalidates every target at write time."""

    def __init__(self):
        self.latest = {}

    def context(self, item, context):
        node = item["node_id"]
        if node not in self.latest:
            return context
        base = self.latest[node]
        related = []
        if base and (
            base["paragraph"] < item["paragraph"]
            or story_history.parallel_source(item, base)
        ):
            related.append(candidate(base, item))
        return {**context, "related": related}

    def accept(self, row, decision):
        if decision.action in ("pending", "reject", "merge", "separate"):
            return
        node = row["node_id"]
        if decision.action == "archive":
            self.latest[node] = None
        elif story_history.public_state(row):
            self.latest[node] = {
                **row,
                "value": decision.value or row["value"],
                "operation": "create"
                if decision.action in ("correct", "approve")
                else decision.action,
            }

    def competing(self, item, context):
        node = item["node_id"]
        if node in self.latest:
            return self.latest[node] is not None
        return any(
            r["active"] or r.get("conflicting") for r in context.get("history", ())
        )

    def duplicate(self, item, context, decision):
        # Only coalesce a positive, independently validated verdict. Distinct
        # untagged events and aliases have unique node IDs even on equal text.
        if (
            item["operation"] != "create"
            or item["kind"] == "event"
            or decision.action not in ("approve", "correct")
            or not story_history.public_state(item)
        ):
            return None
        value = canonical(decision.value or item["value"])
        return next(
            (
                base
                for base in context["related"]
                if not base.get("restricted") and canonical(base["value"]) == value
            ),
            None,
        )


def _place(row):
    return row["chapter"], row["paragraph"]


def _shared_view(left, right):
    return (
        not left["known_by"]
        or not right["known_by"]
        or not set(left["known_by"]).isdisjoint(right["known_by"])
    )


def boundaries(db, batch, decisions):
    """Check time and audience without disclosing unselected rows to a model.

    An unresolved change between two identical states can make the latter a
    return to the earlier state. Keep that source independent until resolved.
    """
    subjects = sorted({row["subject"] for row in batch})
    rows = db.execute(
        """SELECT id,status,payload FROM facts WHERE status!='rejected' AND revealed<=?
           AND json_extract(payload,'$.subject') IN ("""
        + ",".join("?" for _ in subjects)
        + ")",
        [max(r["revealed"] for r in batch), *subjects],
    )
    approved, pending = defaultdict(list), defaultdict(list)
    nodes = {row["node_id"] for row in batch}
    index = {row["id"]: row for row in batch}
    for key, status, payload in rows:
        if key in decisions:
            continue
        row = story_history.metadata({**json.loads(payload), "id": key})
        if row["node_id"] not in nodes or row["operation"] == "merge":
            continue
        index[key] = row
        (pending if status == "pending" else approved)[row["node_id"]].append(row)
    for row in batch:
        if decisions[row["id"]].action == "pending":
            pending[row["node_id"]].append(row)
    for row in ordered(batch, decisions):
        key, node = row["id"], row["node_id"]
        choice = decisions[key]
        if choice.action == "merge" and choice.target in index:
            base = index[choice.target]
            start, end = sorted((_place(row), _place(base)))
            if any(
                start < _place(other) < end
                and _shared_view(other, row)
                and (
                    other["operation"] != "create"
                    or canonical(other["value"]) != canonical(base["value"])
                )
                for other in pending[node]
            ):
                yield key, "两处之间有尚未核实的状态变化，不能确定是否恢复了原状态。"
        if choice.action in ("approve", "correct"):
            if any(
                other["revealed"] == row["revealed"]
                and (
                    not story_history.public_state(other)
                    or not story_history.public_state(row)
                )
                and _shared_view(row, other)
                for other in approved[node]
            ):
                yield key, "同一生效章还有视角或时限重叠的记录，请核对适用范围。"
            approved[node].append(row)
