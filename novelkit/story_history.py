"""Versioned facts share a node. Corrections keep a separate, local audit trail.

The original facts table is the source of truth. Old rows get their node keys
on read, and never have to be migrated, renumbered or approved again.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from . import memory, storage, story_tree


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fact_history (
        seq INTEGER PRIMARY KEY, fact_id TEXT NOT NULL, actor TEXT NOT NULL,
        action TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        before TEXT NOT NULL)""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS history_actor ON fact_history(fact_id,actor)"
    )
    # A reviewed draft and its original extraction both identify this record.
    db.execute("""CREATE TABLE IF NOT EXISTS revision_sources (
        fact_id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL)""")


def _exists(db):
    return (
        db is not None
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fact_history'"
        ).fetchone()
    )


def manual_ids(db):
    if not _exists(db):
        return set()
    return {
        row[0]
        for row in db.execute(
            "SELECT DISTINCT fact_id FROM fact_history WHERE actor='human'"
        )
    }


def record(db, key, action, *, actor="human"):
    row = db.execute("SELECT status,payload FROM facts WHERE id=?", (key,)).fetchone()
    if not row:
        raise storage.Conflict("记忆记录已变更，请刷新")
    # Only revisions change the payload. Status changes do not
    # copy the full fact on each approval/undo cycle.
    revises = action in (
        "edit",
        "merge",
        "unmerge",
        "correct",
        "separate",
        "cite",
        "update",
        "append",
        "archive",
        "undo_revision",
    )
    before = json.loads(row[1]) if revises else {}
    before["status"] = row[0]
    db.execute(
        "INSERT INTO fact_history(fact_id, actor, action, before) VALUES (?,?,?,?)",
        (key, actor, action, json.dumps(before, ensure_ascii=False)),
    )


def attach(db, items):
    index = {item["id"]: item for item in items}
    for item in items:
        item["revisions"] = []
    if not _exists(db):
        return
    for key, actor, action, at, before in db.execute(
        "SELECT fact_id,actor,action,at,before FROM fact_history ORDER BY seq"
    ):
        if key in index:
            index[key]["revisions"].append(
                {
                    "actor": actor,
                    "action": action,
                    "at": at,
                    "before": json.loads(before),
                }
            )


def metadata(item):
    """Expose a uniform read model, without changing legacy fingerprints."""
    item.setdefault("operation", "create")
    item.setdefault("topic", "")
    item.setdefault("target_id", "")
    item["node_id"] = story_tree.node_id(item)
    return item


def visible(items, number, viewpoint):
    """Resolve the reader's timeline before checking expiry and source hashes."""
    current = defaultdict(list)
    for item in items:
        if item.get("status", "approved") != "approved" or item["revealed"] > number:
            continue
        if viewpoint and (item.get("known_from") or 0) > number:
            continue
        if item["known_by"] and viewpoint not in item["known_by"]:
            continue
        if item.get("operation") == "merge":
            continue  # A parallel citation, never a new state.
        if item["kind"] == "preference":
            if item["until"] is None or item["until"] >= number:
                yield item
            continue
        group = current[story_tree.node_id(item)]
        if group:
            if group[0]["revealed"] > item["revealed"]:
                continue
            if group[0]["revealed"] < item["revealed"]:
                group.clear()
        group.append(item)
    for group in current.values():
        # Explicit links disambiguate two changes in the same chapter.
        replaced = {i.get("target_id") for i in group if i.get("target_id")}
        latest = [i for i in group if i["id"] not in replaced]
        if any(i.get("operation") == "archive" for i in latest):
            continue
        valid = [i for i in latest if i["until"] is None or i["until"] >= number]
        if (
            valid
            and len({" ".join(i["value"].split()).rstrip("。") for i in valid}) == 1
        ):
            yield valid[-1]


def protect_children(db, key):
    dependent = db.execute(
        """SELECT 1 FROM facts WHERE status='approved'
           AND json_extract(payload,'$.target_id')=? LIMIT 1""",
        (key,),
    ).fetchone()
    if dependent:
        raise storage.Conflict("已有生效版本或合并出处依赖此记录，请先停用后续版本")


def public_state(item):
    return (
        not item.get("known_by")
        and item.get("known_from") is None
        and item.get("until") is None
        and item["chapter"] == item["revealed"]
    )


def parallel_source(item, base):
    """A second citation within one public chapter never changes reveal order."""
    return (
        item["chapter"] == base["chapter"]
        and item["paragraph"] != base["paragraph"]
        and public_state(item)
        and public_state(base)
        and base.get("operation", "create") == "create"
    )


def link(db, item, raw, *, fresh, exclude=None, replay=None):
    """Resolve a proposed link against an approved, in-scope predecessor.

    Called both when saving a draft and on approval. Never trust a node ID,
    canonical text, previous status or version supplied by a client or model.
    """
    op = raw.get("operation", "create")
    target = raw.get("target_id", "")
    if op == "create":
        if target:
            raise memory.MemoryInputError("新建记忆不能指定旧版本")
        return item
    if (
        op not in ("update", "append", "archive", "merge")
        or not isinstance(target, str)
        or not target
    ):
        raise memory.MemoryInputError("请指定有效的版本操作和原记录")
    row = db.execute(
        "SELECT payload FROM facts WHERE id=? AND status='approved'", (target,)
    ).fetchone()
    if not row or target == exclude:
        raise storage.Conflict("原版本不存在或未确认，请重新选择")
    base = metadata({**json.loads(row[0]), "id": target})
    if base["operation"] in ("archive", "merge") or base["kind"] == "preference":
        raise memory.MemoryInputError("请选择生效中的剧情记录")
    if any(item[k] != base[k] for k in ("kind", "subject", "object")):
        raise memory.MemoryInputError("新版本的类别、主体和关联名称须与原记录一致")
    if item.get("topic") and item["topic"] != base["topic"]:
        raise memory.MemoryInputError("同一条记忆的主题不能变更")
    earlier = (item["chapter"], item["paragraph"]) <= (
        base["chapter"],
        base["paragraph"],
    )
    if item["chapter"] < base["revealed"] or (
        earlier and not (op == "merge" and parallel_source(item, base))
    ):
        raise memory.MemoryInputError("请引用原版本揭露后、原出处之后的新段落")
    if base["known_by"] and (
        not item["known_by"] or not set(item["known_by"]) <= set(base["known_by"])
    ):
        raise memory.MemoryInputError("新版本不得扩展原记录的知情人范围")
    if (item["known_from"] or item["revealed"]) < (base["known_from"] or 0):
        raise memory.MemoryInputError("新版本不得提前角色获知章")
    if op == "archive" and item["until"] is not None:
        raise memory.MemoryInputError("失效记录无需设置结束章")
    if not fresh(base):
        raise storage.Conflict("原版本依据已变更，请先核对原文")
    item.update(
        operation=op,
        target_id=target,
        node_id=base["node_id"],
        target_digest=hashlib.sha256(row[0].encode()).hexdigest(),
    )
    if base["topic"]:
        item["topic"] = base["topic"]
    if op == "merge":
        item["value"] = base["value"]
    # Limit the lookup to possible competitors instead of rebuilding the book
    # for each draft. The visible index covers status and reveal range.
    peers = []
    for key, payload in db.execute(
        """SELECT id,payload FROM facts WHERE status='approved' AND revealed BETWEEN ? AND ?
           AND json_extract(payload,'$.subject')=? ORDER BY revealed,rowid""",
        (base["revealed"], item["revealed"], item["subject"]),
    ):
        if key != exclude:
            candidate = metadata({**json.loads(payload), "id": key})
            if candidate["node_id"] == base["node_id"]:
                peers.append(candidate)
    for viewer in item["known_by"] or [""]:
        if not any(r["id"] == target for r in visible(peers, item["revealed"], viewer)):
            # A repeated extraction can name the predecessor it superseded.
            # Only the ingestion path may skip an identical, stored version.
            if replay and replay(item):
                return item
            raise storage.Conflict("原版本在此章已失效或有更新，请选择生效中的版本")
    return item
