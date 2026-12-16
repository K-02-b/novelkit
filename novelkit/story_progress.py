"""Durable observer checkpoints in the same database as the drafts.

A linked extraction owns only the IDs it inserted. Never infer ownership from
the chapter, status or the legacy .observer.json completion marker.
"""

from __future__ import annotations

import json
from collections import defaultdict

from . import story


def _exists(db, table):
    return (
        db is not None
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _waiting(db, chapter=None):
    if not _exists(db, "observer_reviews"):
        return
    # The reviewer commits one batch at a time. A crash after any commit
    # must not repeat even pending verdicts, manual edits or an undone review.
    query = """SELECT r.chapter,r.fact_id FROM observer_reviews r
               JOIN facts f ON f.id=r.fact_id AND f.status='pending'
               WHERE NOT EXISTS (SELECT 1 FROM fact_history h
                                 WHERE h.fact_id=r.fact_id AND h.actor='human')"""
    if _exists(db, "review_decisions"):
        query += """ AND NOT EXISTS (SELECT 1 FROM review_decisions d
                                     WHERE d.fact_id=r.fact_id)"""
    if chapter is not None:
        query += " AND r.chapter=?"
    yield from db.execute(
        query + " ORDER BY r.rowid", () if chapter is None else (chapter,)
    )


def snapshot(work, linked):
    """Read-only, including when no story database or checkpoints exist."""
    completed, waiting, parts = {}, defaultdict(list), {}
    with story._database(work) as db:
        if _exists(db, "observer_chapters"):
            completed = dict(db.execute("SELECT chapter,digest FROM observer_chapters"))
        if linked:
            for number, key in _waiting(db):
                waiting[number].append(key)
        if _exists(db, "observer_parts"):
            parts = {
                (number, token): count
                for number, token, count in db.execute(
                    """SELECT chapter,token,COUNT(*) FROM observer_parts
                       GROUP BY chapter,token"""
                )
            }
        return completed, waiting, parts, story._settings(db)["version"]


def complete(db, chapter, digest, ids):
    """Called inside add_drafts, even if the chapter had no new facts."""
    db.execute("""CREATE TABLE IF NOT EXISTS observer_chapters(
        chapter INTEGER PRIMARY KEY, digest TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS observer_reviews(
        chapter INTEGER NOT NULL, fact_id TEXT PRIMARY KEY)""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS waiting_chapter ON observer_reviews(chapter)"
    )
    db.execute(
        """DELETE FROM observer_reviews WHERE chapter=? AND NOT EXISTS (
           SELECT 1 FROM observer_chapters WHERE chapter=? AND digest=?)""",
        (chapter, chapter, digest),
    )
    db.execute(
        "INSERT OR REPLACE INTO observer_chapters VALUES (?,?)", (chapter, digest)
    )
    db.executemany(
        "INSERT INTO observer_reviews VALUES (?,?)", ((chapter, key) for key in ids)
    )
    if _exists(db, "observer_parts"):
        db.execute("DELETE FROM observer_parts WHERE chapter=?", (chapter,))


def remaining(work, chapter, allowed):
    """Selections may shrink after consent, never grow to include other jobs."""
    with story._database(work) as db:
        return [key for _, key in _waiting(db, chapter) if key in allowed]


def reviewed(work, ids):
    with story._database(work, write=True) as db:
        db.executemany(
            "DELETE FROM observer_reviews WHERE fact_id=?", ((key,) for key in ids)
        )


def load_parts(work, chapter, token):
    with story._database(work) as db:
        if not _exists(db, "observer_parts"):
            return {}
        parts = {}
        for part, payload in db.execute(
            "SELECT part,payload FROM observer_parts WHERE chapter=? AND token=?",
            (chapter, token),
        ):
            try:
                parts[part] = json.loads(payload)
            except (TypeError, ValueError):
                continue  # Retry the damaged part within the original budget.
        return parts


def save_part(work, chapter, token, part, drafts, shown):
    """Store only validated draft fields. No raw replies, prompts or client options."""
    with story._database(work, write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS observer_parts(
            chapter INTEGER NOT NULL, token TEXT NOT NULL, part INTEGER NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY(chapter,part))""")
        db.execute(
            "DELETE FROM observer_parts WHERE chapter=? AND token!=?", (chapter, token)
        )
        db.execute(
            "INSERT OR REPLACE INTO observer_parts VALUES (?,?,?,?)",
            (
                chapter,
                token,
                part,
                json.dumps(
                    {"drafts": drafts, "shown": list(shown)}, ensure_ascii=False
                ),
            ),
        )
