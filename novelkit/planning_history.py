"""Persistent batch manifests for planning reviews.

Only the manifest and decisions live here. The before-images are the same
revisions used by the single-record editor. Count revisions per record so
even an edit followed by a restore in the same second invalidates old undo.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from datetime import datetime

from . import planning, storage

_PAGE = 10
_DETAIL = 20
_CHANGED = "审核记录或待审范围已变化，请刷新后核对"


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS review_runs(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, mode TEXT NOT NULL,
        model TEXT NOT NULL, created TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS review_items(
        run_id TEXT NOT NULL, plan_id TEXT NOT NULL, entity TEXT NOT NULL,
        attribute TEXT NOT NULL, revision INTEGER NOT NULL, decision TEXT,
        reason TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(run_id,plan_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS plan_revisions ON revisions(id)")


def _available(db):
    return (
        db is not None
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_runs'"
        ).fetchone()
    )


def _run(db, kind, key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise planning.Error("请选择审核记录")
    if _available(db):
        row = db.execute(
            "SELECT mode,model,created,undone FROM review_runs WHERE kind=? AND id=?",
            (kind, key),
        ).fetchone()
        if row:
            mode, model, at, undone = row
            return {
                "id": key,
                "mode": mode,
                "model": model,
                "at": at,
                "undone": bool(undone),
            }
    raise storage.Conflict(_CHANGED)


def _entries(db, key):
    # A later manual decision must neither be sent to the model on resume
    # nor be overwritten by a rollback of an earlier run.
    for pid, entity, attr, decision, reason, model, unchanged in db.execute(
        """
        SELECT i.plan_id,i.entity,i.attribute,i.decision,i.reason,i.model,
           (p.id IS NOT NULL AND (i.decision IS NOT NULL OR p.status='pending')
           AND i.revision=(SELECT COUNT(*) FROM revisions WHERE id=i.plan_id))
        FROM review_items i LEFT JOIN plans p ON p.id=i.plan_id
        WHERE i.run_id=? ORDER BY i.rowid""",
        (key,),
    ):
        if decision is None and not unchanged:
            decision, reason = "skipped", "规划已另行处理或修改"
        yield {
            "id": pid,
            "entity": entity,
            "attribute": attr,
            "decision": decision,
            "reason": reason,
            "model": model,
            "unchanged": bool(unchanged),
        }


def _summary(db, kind, key):
    info = _run(db, kind, key)
    counts = Counter(approve=0, revise=0, reject=0, pending=0, skipped=0)
    remaining = []
    safe = True
    for row in _entries(db, key):
        if not row["decision"]:
            remaining.append(row["id"])
        else:
            counts[row["decision"]] += 1
            if row["decision"] != "skipped" and not row["unchanged"]:
                safe = False
    processed = sum(counts.values())
    return {
        **info,
        "total": processed + len(remaining),
        "processed": processed,
        "counts": dict(counts),
        "remaining": [] if info["undone"] else remaining,
        "can_undo": bool(safe and not info["undone"] and processed > counts["skipped"]),
    }


def history(work, body):
    kind, offset = body.get("kind"), body.get("offset", 0)
    if (
        kind not in planning.KINDS
        or type(offset) is not int
        or not 0 <= offset <= 2**31
    ):
        raise planning.Error("请检查审核记录类型与页码")
    with planning._database(work) as db:
        if "run_id" in body:
            key = _run(db, kind, body["run_id"])["id"]
            rows = [row for row in _entries(db, key) if row["decision"]]
            return {
                "ok": True,
                "total": len(rows),
                "entries": rows[offset : offset + _DETAIL],
            }
        if not _available(db):
            return {"ok": True, "total": 0, "runs": []}
        total = db.execute(
            "SELECT COUNT(*) FROM review_runs WHERE kind=?", (kind,)
        ).fetchone()[0]
        runs = [
            _summary(db, kind, row[0])
            for row in db.execute(
                "SELECT id FROM review_runs WHERE kind=? ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (kind, _PAGE, offset),
            )
        ]
        return {"ok": True, "total": total, "runs": runs}


def check_resume(db, kind, mode, key, ids):
    info = _summary(db, kind, key)
    if info["mode"] != mode or not ids or set(info["remaining"]) != set(ids):
        raise storage.Conflict(_CHANGED)


def enqueue(db, kind, mode, model, rows, key=None):
    """Keep one resumable manifest across all batches of a generation job."""
    if key is None:
        _schema(db)
        key = uuid.uuid4().hex
        db.execute(
            "INSERT INTO review_runs(id,kind,mode,model,created) VALUES(?,?,?,?,?)",
            (key, kind, mode, model, datetime.now().isoformat(timespec="seconds")),
        )
    else:
        run = _run(db, kind, key)
        if run["undone"] or run["mode"] != mode or run["model"] != model:
            raise storage.Conflict(_CHANGED)
    db.executemany(
        """INSERT INTO review_items(run_id,plan_id,entity,attribute,revision)
                      VALUES(?,?,?,?,(SELECT COUNT(*) FROM revisions WHERE id=?))""",
        ((key, r["id"], r["entity"], r["attribute"], r["id"]) for r in rows),
    )
    return key


def begin(db, kind, mode, model, rows, skipped, resume=None):
    """Run in the caller's write transaction, even before the first AI call."""
    if resume is not None:
        check_resume(db, kind, mode, resume, [i["id"] for i in rows])
        key = resume
        db.execute("UPDATE review_runs SET model=? WHERE id=?", (model, key))
    else:
        key = enqueue(db, kind, mode, model, rows)
    db.executemany(
        "UPDATE review_items SET decision='skipped',reason=? WHERE run_id=? AND plan_id=?",
        ((reason, key, pid) for pid, reason in skipped.items()),
    )
    return key


def record(db, key, pid, decision, reason, model=""):
    # The matching call to planning._previous adds exactly one revision.
    written = db.execute(
        """UPDATE review_items SET revision=revision+1,decision=?,reason=?,model=?
        WHERE run_id=? AND plan_id=? AND decision IS NULL
        AND revision+1=(SELECT COUNT(*) FROM revisions WHERE id=?)""",
        (decision, reason, model, key, pid, pid),
    )
    if written.rowcount != 1:
        raise storage.Conflict(_CHANGED)


@storage.locked()
def undo(work, body):
    kind, key = body.get("kind"), body.get("run_id")
    if kind not in planning.KINDS:
        raise planning.Error("请选择规划类别")
    with planning._database(work, write=True) as db:
        if body.get("version") != planning._version(db):
            raise storage.Conflict(_CHANGED)
        if not _summary(db, kind, key)["can_undo"]:
            raise storage.Conflict(
                "本批已撤销、没有改动或部分规划已再次修改，无法整批撤销"
            )
        # Read all previous decisions before adding reversal revisions.
        restore = list(
            db.execute(
                """SELECT i.plan_id,
           (SELECT previous FROM revisions WHERE id=i.plan_id ORDER BY rowid DESC LIMIT 1)
           FROM review_items i WHERE i.run_id=? AND i.decision!='skipped'""",
                (key,),
            )
        )
        for pid, raw in restore:
            if not raw:
                raise storage.Conflict(_CHANGED)
            data = json.loads(raw)
            if (
                data.get("status") != "pending"
                or planning._previous(db, pid)[0] != kind
            ):
                raise storage.Conflict(_CHANGED)
            fields = {
                k: data.pop(k) for k in ("model", "status", "manual", "review", "at")
            }
            planning._write(db, pid, kind, data, **fields)
        db.execute("UPDATE review_runs SET undone=1 WHERE id=?", (key,))
        planning._touch(db)
    return planning.book(work)
