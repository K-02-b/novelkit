"""Per-book review lookup history. Never persist prompts, queries or tool text."""

from __future__ import annotations

import json
import re

from . import memory, story

# Keep this list explicit so a future tool's data cannot be stored accidentally.
_TOOLS = frozenset(
    (
        "search_memory",
        "get_entity",
        "list_children",
        "get_memory",
        "get_history",
        "get_relations",
        "get_evidence",
        "get_context",
        "search_source",
        "search_rag",
        "read_passage",
        "auto_context",
        "auto_search",
        "auto_rag",
        "arbitrate",
        "followup",
    )
)
_MODES = frozenset(
    (
        "semantic",
        "lexical",
        "future",
        "past",
        "current",
        "all",
        "through",
        "blocked",
        "automatic",
        "empty",
        "limited",
    )
)


def _exists(db):
    return (
        db is not None
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_trace'"
        ).fetchone()
        is not None
    )


def _number(value, minimum=0):
    return type(value) is int and minimum <= value <= 999999999


def _metadata(events):
    """Only allow known operations and numeric locations, even when reading old data."""
    rows = []
    for event in events:
        if not isinstance(event, dict):
            continue
        tool = event.get("tool")
        if not isinstance(tool, str) or tool not in _TOOLS:
            continue
        hits = event.get("hits")
        row = {"tool": tool, "hits": hits if _number(hits) else 0, "locations": []}
        mode = event.get("mode")
        if isinstance(mode, str) and mode in _MODES:
            row["mode"] = mode
        locations = event.get("locations")
        if isinstance(locations, (list, tuple)):
            seen = set()
            for loc in locations:
                if not isinstance(loc, dict):
                    continue
                chapter, paragraph = loc.get("chapter"), loc.get("paragraph")
                if not _number(chapter) or not _number(paragraph, 1):
                    continue
                if (chapter, paragraph) not in seen:
                    seen.add((chapter, paragraph))
                    row["locations"].append(
                        {"chapter": chapter, "paragraph": paragraph}
                    )
        rows.append(row)
    return rows


def record(db, batch_id, events, *, chapter, index, total, attempts):
    """Join the review transaction. Linked reviews can restart at index 1 per chapter."""
    db.execute("""CREATE TABLE IF NOT EXISTS review_trace(
        seq INTEGER PRIMARY KEY, batch_id TEXT NOT NULL, chapter INTEGER NOT NULL,
        position INTEGER NOT NULL, total INTEGER NOT NULL, attempts INTEGER NOT NULL,
        queries INTEGER NOT NULL, events TEXT NOT NULL)""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS review_trace_batch ON review_trace(batch_id,seq)"
    )
    data = _metadata(events)
    db.execute(
        """INSERT INTO review_trace(batch_id,chapter,position,total,attempts,queries,events)
           VALUES (?,?,?,?,?,?,?)""",
        (
            batch_id,
            chapter,
            index,
            total,
            attempts,
            len(data),
            json.dumps(data, separators=(",", ":")),
        ),
    )


def _page(db, batch, before, limit):
    entries = []
    for seq, chapter, index, total, attempts, raw in db.execute(
        """SELECT seq,chapter,position,total,attempts,events FROM review_trace
           WHERE batch_id=? AND seq<? ORDER BY seq DESC LIMIT ?""",
        (batch, before, limit + 1),
    ):
        if len(entries) == limit:
            return {"entries": entries, "before": entries[-1]["seq"]}
        # Metadata is optional. A damaged trace must not block existing
        # memory inspection, and is never reported as a fresh tool result.
        try:
            events = json.loads(raw)
        except (TypeError, ValueError, RecursionError):
            events = None
        entries.append(
            {
                "seq": seq,
                "chapter": chapter,
                "index": index,
                "total": total,
                "attempts": attempts,
                "events": _metadata(events) if isinstance(events, list) else [],
                **({} if isinstance(events, list) else {"unavailable": True}),
            }
        )
    return {"entries": entries, "before": None}


def attach(db, batches):
    """Keep normal book refreshes small, without migrating pre-trace workspaces."""
    if not batches or not _exists(db):
        return
    for batch in batches:
        key = batch["id"]
        count, attempts, queries = db.execute(
            "SELECT COUNT(*),SUM(attempts),SUM(queries) FROM review_trace WHERE batch_id=?",
            (key,),
        ).fetchone()
        if count:
            batch["trace"] = {
                "count": count,
                "attempts": attempts,
                "queries": queries,
                **_page(db, key, 2**63 - 1, 2),
            }


def page(work, batch, before):
    """Older groups for one review in this book, newest first."""
    if (
        not re.fullmatch(r"[a-f0-9]{32}", batch)
        or not re.fullmatch(r"[1-9][0-9]{0,18}", before)
        or int(before) >= 2**63
    ):
        raise memory.MemoryInputError("请检查审核批次和查证记录页码")
    with story._database(work) as db:
        if not _exists(db):
            return {"entries": [], "before": None}
        return _page(db, batch, int(before), 10)
