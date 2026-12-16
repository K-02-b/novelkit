"""Corroborate earlier hints without rewriting their status or reveal date.

The later approval is the only fact eligible for translation. A link belongs
to its review batch, so undoing that batch simply exposes the old draft again.
"""

from __future__ import annotations

import json
from collections import defaultdict

from . import signals, story, story_history, story_tree

MAX_CHARS = 750  # Per draft, independent of how many other drafts remain in its batch.


def _citation(item):
    return {k: item[k] for k in ("id", "chapter", "paragraph", "value", "quote")}


def _group(item):
    return tuple(item.get(k, "") for k in ("kind", "subject", "object", "topic"))


def _eligible(item):
    # Never interpret a claim about a private or time-limited state as a
    # second, unrestricted source for another version of it.
    return (
        item["kind"] != "preference"
        and item.get("operation", "create") == "create"
        and not item.get("known_by")
        and item.get("known_from") is None
        and item.get("until") is None
        and item["revealed"] == item["chapter"]
    )


def active(work, db, *, through=None, earlier=None):
    """Read only existing links. Do not hide a hint in chapters before its proof."""
    if (
        db is None
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='clue_links'"
        ).fetchone()
    ):
        return {}
    sql = """SELECT c.earlier,c.later,e.payload,l.payload
           FROM clue_links c
           JOIN review_batches b ON b.id=c.batch_id AND b.undone=0
           JOIN facts e ON e.id=c.earlier AND e.status='pending' AND e.fingerprint=c.fingerprint
           JOIN facts l ON l.id=c.later AND l.status='approved'
           JOIN review_decisions d ON d.batch_id=c.batch_id AND d.fact_id=c.later
                AND d.fingerprint=l.fingerprint AND d.decision='approve'
           WHERE l.revealed<=? AND NOT EXISTS(
               SELECT 1 FROM fact_history h
               WHERE h.fact_id IN (c.earlier,c.later) AND h.actor='human')"""
    params = [999999999 if through is None else through]
    # Candidate selection checks only its highest-ranked matches. Do not
    # re-read every other chapter's proof for each model request.
    if earlier is not None:
        sql += " AND c.earlier=?"
        params.append(earlier)
    cache, links = {}, {}
    for early, late, first, proof in db.execute(
        sql + " ORDER BY l.revealed,d.seq", params
    ):
        if (
            early not in links
            and story._fresh(work, json.loads(first), cache)
            and story._fresh(work, json.loads(proof), cache)
        ):
            links[early] = late
    return links


def attach(work, db, items):
    """These paired citations are for the management UI, never translation."""
    links = active(work, db)
    if links:
        index = {item["id"]: item for item in items}
        for early, late in links.items():
            index[early]["resolved_by"] = _citation(index[late])
            index[late]["corroborates"] = _citation(index[early])


def candidates(work, db, batch, *, sources=None):
    """Offer at most three unverified clues per later draft, ranked by relevance."""
    result = {item["id"]: [] for item in batch}
    if db is None or not batch:
        return result
    manual = story_history.manual_ids(db)
    cache = {}
    allowed = [
        item
        for item in batch
        if item["id"] not in manual
        and item.get("status", "pending") == "pending"
        and _eligible(item)
        and story._fresh(work, item, cache)
    ]
    if not allowed:
        return result
    chapter = allowed[0]["chapter"]  # Review batches never cross chapters.
    subjects = sorted({item["subject"] for item in allowed})
    rows = db.execute(
        """SELECT id,payload FROM facts WHERE status='pending' AND revealed<?
           AND json_extract(payload,'$.subject') IN ("""
        + ",".join("?" for _ in subjects)
        + ") ORDER BY revealed DESC,rowid DESC",
        (chapter, *subjects),
    )
    groups = defaultdict(list)
    for key, payload in rows:
        if key not in manual:
            other = {**json.loads(payload), "id": key}
            if _eligible(other):
                groups[_group(other)].append(other)

    for item in allowed:
        clues = result[item["id"]]
        text = (item["value"] + " " + item["quote"]).replace(item["subject"], " ")
        terms = signals.phrases(text)
        event = item["kind"] == "event" and not item.get("topic")
        ranked = sorted(
            groups[_group(item)],
            key=lambda other: (
                other["value"] == item["value"],
                story_tree.relevance(other, terms),
            ),
            reverse=True,
        )
        used = 2
        for other in ranked:
            # Untagged events have separate timelines. A protagonist's name
            # by itself is not evidence of a repeated event.
            if (
                (event and not story_tree.relevance(other, terms))
                or other["digest"] == item["digest"]
                or not story._fresh(work, other, cache)
                or active(work, db, through=chapter, earlier=other["id"])
            ):
                continue
            citation = _citation(other)
            used += len(
                json.dumps(citation, ensure_ascii=False, separators=(",", ":"))
            ) + bool(clues)
            if used > MAX_CHARS:
                break
            if sources is not None:
                sources[other["id"]] = story_history.metadata(
                    {**other, "status": "pending"}
                )
            clues.append(citation)
            if len(clues) == 3:
                break
    return result


def attests(item, context, verdict):
    """Require more than a shared name, an unclassified vote or an invented ID."""
    key = verdict.confirms_id
    evidence = verdict.evidence
    return bool(
        key
        and verdict.action == "approve"
        and verdict.basis in ("direct", "verified")
        and not verdict.target
        and not verdict.value
        and (
            evidence == "quote"
            or (
                evidence.strip()
                and evidence in item["quote"]
                and evidence not in (item["subject"], item["object"])
            )
        )
        and any(other["id"] == key for other in context.get("earlier_clues", ()))
    )


def confirm(work, db, batch_id, item, context, verdict):
    """Called after the later approval, inside the review's write transaction."""
    if not attests(item, context, verdict):
        return False
    early, late = verdict.confirms_id, item["id"]
    # Re-read both sides after model I/O. An optional link must never supersede
    # a human decision or turn a failed approval into an established fact.
    row = db.execute(
        """SELECT l.payload,e.payload,e.fingerprint FROM facts l
           JOIN review_decisions d ON d.fact_id=l.id AND d.fingerprint=l.fingerprint
           JOIN review_batches b ON b.id=d.batch_id AND b.undone=0
           JOIN facts e ON e.id=? AND e.status='pending'
           WHERE l.id=? AND l.status='approved' AND d.decision='approve' AND b.id=?
           AND NOT EXISTS(SELECT 1 FROM fact_history h
                        WHERE h.fact_id IN (e.id,l.id) AND h.actor='human')""",
        (early, late, batch_id),
    ).fetchone()
    if not row:
        return False
    current = {**json.loads(row[0]), "id": late}
    old = {**json.loads(row[1]), "id": early}
    if (
        not _eligible(current)
        or not _eligible(old)
        or not _group(old) == _group(current) == _group(item)
        or _citation(current) != _citation(item)
        or _citation(old) not in context["earlier_clues"]
        or old["chapter"] >= current["chapter"]
        or old["digest"] == current["digest"]
        or not story._fresh(work, old, {})
        or not story._fresh(work, current, {})
        or active(work, db, through=current["chapter"], earlier=early)
    ):
        return False
    db.execute("""CREATE TABLE IF NOT EXISTS clue_links(
        earlier TEXT NOT NULL, later TEXT NOT NULL, batch_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, PRIMARY KEY(earlier,batch_id), UNIQUE(later,batch_id))""")
    return bool(
        db.execute(
            "INSERT OR IGNORE INTO clue_links VALUES (?,?,?,?)",
            (early, late, batch_id, row[2]),
        ).rowcount
    )
