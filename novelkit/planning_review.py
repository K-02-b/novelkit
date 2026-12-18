"""Review existing character and term plans without regenerating them."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import planning, planning_agent, planning_audit, storage, term_planning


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


_BATCH = 3


@dataclass
class Review:
    work: Path
    kind: str
    mode: str
    model: str
    version: str
    stamp: tuple
    pending: list[dict]
    approved: dict
    catalog: dict
    estimate: dict

    def verify(self, db):
        if self.version != planning._version(db):
            raise storage.Conflict("规划已变化，请重新估算剩余待审规划")
        if planning_agent._stamp(self.work, self.kind) != self.stamp:
            raise storage.Conflict("原文、记忆或术语库已变化，请重新估算")


@storage.locked()
def plan(work, *, kind, ids, mode, plan_version, selection):
    if mode != "smart":
        raise planning.Error("请选择有效的审核模式")
    with planning._database(work) as db:
        rows = _selected(db, kind, ids, plan_version)
        stamp = planning_agent._stamp(work, kind)
        catalog = term_planning.catalog(work) if kind == "term" else {}
        approved = planning._approved(work, db, kind, catalog)
        skipped = _blocked(work, rows, approved, catalog)
        for item in rows:
            if not item["evidence"]:
                skipped[item["id"]] = "缺少原文依据"
        pending = [row for row in rows if row["id"] not in skipped]
        calls = math.ceil(len(pending) / _BATCH)
        estimate = {
            "kind": kind,
            "model": selection["model"],
            "mode": mode,
            "total": len(rows),
            "skipped": len(skipped),
            "skip_reasons": [
                {"reason": reason, "count": count}
                for reason, count in Counter(skipped.values()).items()
            ],
            "calls": calls,
            "max_calls": calls,
        }
        estimate["version"] = planning_agent._hash(
            [
                plan_version,
                stamp,
                selection,
                ids,
                skipped,
                estimate,
                planning_audit.SYSTEM,
            ]
        )
        return Review(
            work,
            kind,
            mode,
            selection["model"],
            plan_version,
            stamp,
            pending,
            approved,
            catalog,
            estimate,
        )


def _adjudicate(task, item, verdict):
    group = task.approved[planning._key(item)]
    reason = planning._conflict(item, group, task.catalog)
    if task.kind == "term" and any(
        e["context"] in ("", item["context"])
        and any(rule["translation"] != e["translation"] for rule in item["rules"])
        for e in task.catalog.get(item["entity"], {}).get("entries", ())
    ):
        reason = reason or "与已有译名不同，请人工核对后再确认。"
    return planning._review(item, verdict, reason)


@storage.locked()
def _commit(task, rows, verdicts):
    counts = Counter()
    with planning._database(task.work, write=True) as db:
        task.verify(db)
        for item, verdict in zip(rows, verdicts, strict=True):
            review = _adjudicate(task, item, verdict)
            review.update(model=task.model, mode=task.mode)
            decision = review["decision"]
            counts[decision] += 1
            status = "pending"
            if decision == "approve":
                status = "approved"
                task.approved[planning._key(item)].append(item)
            key = item["id"]
            _, _, original, model = planning._previous(db, key)
            planning._write(
                db,
                key,
                task.kind,
                original,
                model=model,
                manual=item["manual"],
                status=status,
                review=review,
            )
        planning._touch(db)
        task.version = planning._version(db)
    return counts


def run(task, client):
    counts = Counter()
    total = len(task.pending)
    for offset in range(0, total, _BATCH):
        rows = task.pending[offset : offset + _BATCH]
        with storage.locked(), planning._database(task.work) as db:
            task.verify(db)
        print(
            f"正在审核规划（{offset // _BATCH + 1}/{task.estimate['calls']}），本批 {len(rows)} 条",
            flush=True,
        )
        verdicts = planning_audit.review(
            client,
            task.model,
            task.kind,
            [planning.proposal(row) for row in rows],
            strict=True,
        )
        counts.update(_commit(task, rows, verdicts))
        print(
            f"已审核 {offset + len(rows)}/{total} 条，确认 {counts['approve']} 条，待人工核对 {counts['pending']} 条。",
            flush=True,
        )
    return counts
