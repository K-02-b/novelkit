"""Review existing character and term plans without regenerating them."""

from __future__ import annotations

import re
from collections import defaultdict

from . import planning, storage, term_planning


def _selected(db, kind, ids, version):
    if (
        kind not in planning.KINDS
        or not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, str) and re.fullmatch("[0-9a-f]{32}", i) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise planning.Error("请选择同一类别的待审核规划，不能重复选择")
    if planning._version(db) != version:
        raise storage.Conflict("规划已变化，请重新载入后核对")
    wanted = set(ids)
    selected = [
        item
        for item in planning._records(db, kind)
        if item["id"] in wanted and item["status"] == "pending"
    ]
    if len(selected) != len(ids):
        raise storage.Conflict("所选规划的类别或审核状态已变化，请重新载入")
    return selected


def _blocked(work, rows, approved, catalog):
    cache = {}
    reasons = {}
    for item in rows:
        if not planning._fresh(work, item, cache):
            reason = "原文依据有变，请编辑核对"
        else:
            reason = planning._conflict(item, approved[planning._key(item)], catalog)
        if reason:
            reasons[item["id"]] = reason
    return reasons


def _competing(rows):
    """Do not let list order decide which overlapping proposal wins."""
    groups = defaultdict(list)
    for item in rows:
        groups[planning._key(item)].append(item)
    return {
        item["id"]: "本批有适用范围重叠的规划，请核对后单独确认"
        for group in groups.values()
        if len(group) > 1
        for item in group
        if planning._conflict(item, group, {})
    }


@storage.locked()
def batch(work, body):
    kind, decision = body.get("kind"), body.get("decision")
    if decision not in ("approve", "reject"):
        raise planning.Error("请选择批量确认或忽略")
    with planning._database(work, write=True) as db:
        rows = _selected(db, kind, body.get("ids"), body.get("version"))
        reasons = {}
        if decision == "approve":
            catalog = term_planning.catalog(work) if kind == "term" else {}
            approved = planning._approved(work, db, kind, catalog)
            reasons = _blocked(work, rows, approved, catalog)
            reasons.update(_competing(r for r in rows if r["id"] not in reasons))
        for row in rows:
            key = row["id"]
            if key in reasons:
                continue
            _, _, record, model = planning._previous(db, key)
            planning._write(
                db,
                key,
                kind,
                record,
                model=model,
                manual=True,
                status="approved" if decision == "approve" else "rejected",
            )
        changed = len(rows) - len(reasons)
        if changed:
            planning._touch(db)
    result = planning.book(work)
    result["batch"] = {
        "changed": changed,
        "skipped": [{"id": key, "reason": reason} for key, reason in reasons.items()],
    }
    return result
