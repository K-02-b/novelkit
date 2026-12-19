"""Review existing character and term plans without regenerating them."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import (
    planning,
    planning_agent,
    planning_audit,
    planning_full_review,
    planning_history,
    storage,
    term_planning,
)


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


def _blocked(work, rows, approved, catalog, *, allow_revision=False):
    cache = {}
    reasons = {}
    for item in rows:
        if not planning._fresh(work, item, cache):
            reason = "原文依据有变，请编辑核对"
        elif allow_revision:
            # A reviewer may narrow the range of a new suggestion to avoid
            # an active plan, but never work around glossary protection.
            reason = planning._authority(item, catalog)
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
        run_id = planning_history.begin(db, kind, "manual", "", rows, reasons)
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
            planning_history.record(
                db,
                run_id,
                key,
                decision,
                "手动批量确认" if decision == "approve" else "手动批量忽略",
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


def _budget(count, mode):
    calls = math.ceil(count / _BATCH)
    return {
        "calls": calls,
        "max_calls": calls
        * (planning_full_review.MAX_ATTEMPTS if mode == "full" else 1),
    }


def _policy(kind, mode):
    return (
        planning_full_review.policy_version(kind)
        if mode == "full"
        else planning_audit.SYSTEM
    )


@dataclass
class FollowUp:
    """Review the new, unchanged rows only, using the existing resume path."""

    mode: str
    selection: dict
    stamp: tuple
    run_id: str | None = None

    def enqueue(self, db, kind, rows):
        self.run_id = planning_history.enqueue(
            db, kind, self.mode, self.selection["model"], rows, self.run_id
        )

    @storage.locked()
    def prepare(self, task):
        if not self.run_id:
            return None
        with planning._database(task.work) as db:
            ids = planning_history._summary(db, task.kind, self.run_id)["remaining"]
            version = planning._version(db)
        if not ids:
            return None
        review = plan(
            task.work,
            kind=task.kind,
            ids=ids,
            mode=self.mode,
            plan_version=version,
            selection=self.selection,
            resume=self.run_id,
        )
        if review.stamp != self.stamp or (
            review.estimate["max_calls"] > task.estimate["review"]["max_calls"]
        ):
            raise storage.Conflict("审核材料或范围已变化，请从审核记录重新估算")
        return review


def link(task, *, mode, selection):
    """Bind the optional second model and its maximum cost to a generation estimate."""
    if task.audit or mode not in ("smart", "full"):
        raise planning.Error("请选择一种规划审核模式")
    # The character planner does not use the glossary, but full review can read it.
    stamp = planning_agent._stamp(task.work, task.kind, include_glossary=mode == "full")
    estimate = task.estimate
    count = estimate["calls"] * planning_agent.MAX_PLANS
    maximum = _budget(count, mode)["max_calls"]
    estimate["review"] = {
        "mode": mode,
        "model": selection["model"],
        "max_calls": maximum,
    }
    estimate["max_calls"] += maximum
    with planning._database(task.work) as db:
        estimate["version"] = planning_agent._hash(
            [
                estimate,
                planning._version(db),
                stamp,
                selection,
                _policy(task.kind, mode),
            ]
        )
    return FollowUp(mode, selection, stamp)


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
    reserved: dict
    estimate: dict
    rows: list[dict]
    skipped: dict
    run_id: str | None

    def verify(self, db):
        if self.version != planning._version(db):
            raise storage.Conflict("规划已变化，请重新估算剩余待审规划")
        if (
            planning_agent._stamp(
                self.work, self.kind, include_glossary=self.mode == "full"
            )
            != self.stamp
        ):
            raise storage.Conflict("原文、记忆或术语库已变化，请重新估算")


@storage.locked()
def plan(work, *, kind, ids, mode, plan_version, selection, resume=None):
    if mode not in ("smart", "full"):
        raise planning.Error("请选择有效的审核模式")
    with planning._database(work) as db:
        rows = _selected(db, kind, ids, plan_version)
        if resume is not None:
            planning_history.check_resume(db, kind, mode, resume, ids)
        full = mode == "full"
        stamp = planning_agent._stamp(work, kind, include_glossary=full)
        catalog = term_planning.catalog(work) if kind == "term" else {}
        approved = planning._approved(work, db, kind, catalog)
        skipped = _blocked(work, rows, approved, catalog, allow_revision=full)
        reserved = defaultdict(list)
        for old in planning._records(db, kind):
            if old["manual"] and old["status"] != "approved":
                reserved[planning._key(old)].append(old)
        for item in rows:
            if not item["evidence"]:
                skipped[item["id"]] = "缺少原文依据"
            elif planning._conflict(item, reserved[planning._key(item)], {}):
                skipped[item["id"]] = (
                    "同一范围已有人工编辑或忽略的规划，请核对后自行确认"
                )
        if not full:
            skipped.update(_competing(row for row in rows if row["id"] not in skipped))
        pending = [row for row in rows if row["id"] not in skipped]
        if full:
            # Show competing proposals for the same entity together when possible.
            pending.sort(key=lambda row: (row["entity"], row["attribute"]))
        estimate = {
            "kind": kind,
            "model": selection["model"],
            "mode": mode,
            "total": len(rows),
            "resume": resume,
            "skipped": len(skipped),
            "skip_reasons": [
                {"reason": reason, "count": count}
                for reason, count in Counter(skipped.values()).items()
            ],
            **_budget(len(pending), mode),
        }
        estimate["version"] = planning_agent._hash(
            [
                plan_version,
                stamp,
                selection,
                ids,
                skipped,
                estimate,
                _policy(kind, mode),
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
            reserved,
            estimate,
            rows,
            skipped,
            resume,
        )


def _adjudicate(task, item, verdict):
    group = task.approved[planning._key(item)]
    if task.mode == "full":
        action = verdict["decision"]
        if item["manual"] and action in ("revise", "reject"):
            return {
                "decision": "pending",
                "reason": "保留人工编辑的规划，请核对后自行修改或忽略。",
            }
        if action in ("approve", "revise"):
            candidate = {**item, "rules": verdict.get("rules", item["rules"])}
            conflict = planning._conflict(candidate, group, task.catalog)
            if conflict:
                return {"decision": "pending", "reason": conflict}
            if planning._conflict(candidate, task.reserved[planning._key(item)], {}):
                return {
                    "decision": "pending",
                    "reason": "修正后与人工决定冲突，请核对。",
                }
        return dict(verdict)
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
        choices = [
            (row, _adjudicate(task, row, verdict))
            for row, verdict in zip(rows, verdicts, strict=True)
        ]
        conflicts = _competing(
            {**row, "rules": vote.get("rules", row["rules"])}
            for row, vote in choices
            if vote["decision"] in ("approve", "revise")
        )
        for item, review in choices:
            if item["id"] in conflicts:
                review = {"decision": "pending", "reason": conflicts[item["id"]]}
            review.update(model=task.model, mode=task.mode)
            decision = review["decision"]
            counts[decision] += 1
            key = item["id"]
            _, _, original, model = planning._previous(db, key)
            if decision == "revise":
                original["rules"] = review.pop("rules")
            status = "rejected" if decision == "reject" else "pending"
            if decision in ("approve", "revise"):
                status = "approved"
                task.approved[planning._key(item)].append(
                    {**item, **original, "status": status}
                )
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
            planning_history.record(
                db, task.run_id, key, decision, review["reason"], task.model
            )
        planning._touch(db)
        task.version = planning._version(db)
    return counts


def run(task, client):
    counts = Counter()
    total = len(task.pending)
    if not total and not task.run_id:
        return counts
    with storage.locked(), planning._database(task.work, write=True) as db:
        task.verify(db)
        task.run_id = planning_history.begin(
            db, task.kind, task.mode, task.model, task.rows, task.skipped, task.run_id
        )
        planning._touch(db)
        task.version = planning._version(db)
    # Build the book index once, in the worker. Estimates never run searches.
    index = None
    if task.mode == "full" and total:
        index = planning_full_review.Index(task.work, task.kind)
        if task.stamp != index.stamp:
            raise storage.Conflict("原文、记忆或术语库已变化，请重新估算")
    for offset in range(0, total, _BATCH):
        rows = task.pending[offset : offset + _BATCH]
        with storage.locked(), planning._database(task.work) as db:
            task.verify(db)
        print(
            f"正在审核规划（{offset // _BATCH + 1}/{task.estimate['calls']}），本批 {len(rows)} 条",
            flush=True,
        )
        if index is not None:
            verdicts = planning_full_review.review(
                client, task.model, index, rows, task.approved
            )
        else:
            verdicts = planning_audit.review(
                client,
                task.model,
                task.kind,
                [planning.proposal(row) for row in rows],
                strict=True,
            )
        counts.update(_commit(task, rows, verdicts))
        print(
            f"已审核 {offset + len(rows)}/{total} 条，确认 {counts['approve']} 条，修正后确认 {counts['revise']} 条，忽略 {counts['reject']} 条，待人工核对 {counts['pending']} 条。",
            flush=True,
        )
    return counts
