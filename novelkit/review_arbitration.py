"""Bounded comparisons for unresolved full-review decisions."""

from __future__ import annotations

from . import review_nodes, story_history

GUIDE = """本轮由你仲裁同一主题的分歧。逐条对照 arbitration 中其他记录、主引文、对方原文和节点历史。
草稿不是已证实的事实。相同措辞的事件可能再次发生，须核对是否同一次。不能跨过存疑的状态变化合并。
同义且时段一致用 merge；新增适用场景用 append 并写全新状态；确实发生变化用 update；终止用 archive。
只可关联 related 内有效目标或同组可生效主记录。不同事实被误归同一主题时可用 separate，另填 topic 为明确独立的新主题，
不得借此规避时间变化、知情限制或证据不足。不同说法、条件或猜测应先用工具查证，仍不能判断才 pending，
在 reason 中说明两条记录具体哪里冲突、缺少什么。只给 drafts 中的 ID 提交结论。"""


def rivals(item, batch, context, decisions):
    """Only compare facts within the authorized node and its public history."""
    records = []
    for other in reversed(batch):
        if (
            other["id"] == item["id"]
            or other["node_id"] != item["node_id"]
            or not story_history.public_state(other)
        ):
            continue
        vote = decisions.get(other["id"])
        if vote and vote.action in ("reject", "merge", "separate"):
            continue
        records.append(
            {
                **{k: other[k] for k in ("id", "chapter", "paragraph", "quote")},
                "value": (vote and vote.value) or other["value"],
                "status": "draft",
            }
        )
    confirmed = [
        {**r, "status": "approved"}
        for r in reversed(context.get("history", ()))
        if r["active"] or r.get("conflicting")
    ]
    return (confirmed + records)[:3]


def prepare(evidence, batch, decisions):
    """The second reviewer sees alternatives even when only one answer is missing."""
    sequence = review_nodes.Sequence()
    ordered = review_nodes.ordered(batch, decisions) if decisions else batch
    for row in ordered:
        data = evidence.get(row["id"])
        if data is not None:
            data = sequence.context(row, data)
            evidence[row["id"]] = data
        if decisions:
            sequence.accept(row, decisions[row["id"]])
        if data is None:
            continue
        records = rivals(row, batch, data, decisions)
        if records:
            data["arbitration"] = records


def read(session, context, limit):
    """Reopen the opposing source, independent of keyword or RAG rankings."""
    records = context["arbitration"]
    rows = []
    for r in records:
        args = {"chapter": r["chapter"], "paragraph": r["paragraph"], "radius": 1}
        rows.append(session.source_rows("read_passage", args))
        # These are stored, verified citations included verbatim in arbitration.
        session.passages[r["chapter"], r["paragraph"]].add(r["quote"])
    ranked = [group[i] for i in range(3) for group in rows if i < len(group)]
    chosen = session.pack_passages(ranked, limit=limit) if limit >= 100 else []
    session.note("arbitrate", chosen or records)
    if chosen:
        context["comparison"] = chosen


def record(db, batch_id, key, records):
    """Link to live records, without copying source text into the audit log."""
    if not records:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS review_conflicts(
        batch_id TEXT NOT NULL, fact_id TEXT NOT NULL, other_id TEXT NOT NULL,
        PRIMARY KEY(batch_id, fact_id, other_id))""")
    db.executemany(
        "INSERT INTO review_conflicts VALUES (?,?,?)",
        ((batch_id, key, row["id"]) for row in records),
    )


def attach(db, items):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_conflicts'"
    ).fetchone():
        return
    rows = {i["id"]: i for i in items}
    for batch, key, other in db.execute(
        """SELECT c.batch_id,c.fact_id,c.other_id FROM review_conflicts c
           JOIN review_batches b ON b.id=c.batch_id WHERE b.undone=0"""
    ):
        item, rival = rows.get(key), rows.get(other)
        if not item or not rival:
            continue
        review = item.get("review", {})
        if (
            review.get("batch_id") != batch
            or review["decision"] != "pending"
            or rival["node_id"] != item["node_id"]
            or rival["status"] == "rejected"
            or rival["operation"] == "merge"
            or rival["stale"]
            or rival["revealed"] > item["chapter"]
        ):
            continue
        review.setdefault("conflicts", []).append(
            {
                k: rival[k]
                for k in ("id", "chapter", "paragraph", "quote", "value", "status")
            }
        )
