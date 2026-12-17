"""Supply bounded manuscript evidence even when a reviewer skips its tools."""

from __future__ import annotations

from . import review_arbitration, review_window


def _additional(session, item, window, limit, cache):
    """Prefer other literal mentions, then try similar passages up to this chapter."""
    if limit < 200:
        session.note("auto_search", [], "limited")
        return []
    nearby = {(item["chapter"], item["paragraph"])}
    if window:
        nearby.update((p["chapter"], p["paragraph"]) for p in window["passages"])
    subject = item["subject"]
    # Do not attach a stray field from a neighbouring player's card. Include
    # indirect evidence in narrative, where no explicit panel owner exists.
    owner = review_window.panel_player(session._lines, item["paragraph"] - 1)

    def eligible(row):
        chapter, paragraph = row["chapter"], row["paragraph"]
        if (chapter, paragraph) in nearby:
            return False
        if owner and not item.get("object"):
            who = review_window.panel_player(
                session.corpus.lines[chapter], paragraph - 1
            )
            if who and who != owner:
                return False
        return True

    for name, query, event in (
        ("search_source", subject, "auto_search"),
        (
            "search_rag",
            f"{subject} {item.get('topic') or item['value']}"[:120],
            "auto_rag",
        ),
    ):
        key = name, query
        if key not in cache:
            hits = session.source_rows(name, {"query": query, "scope": "through"})
            mode = "through" if name == "search_source" else session.corpus.last_mode
            cache[key] = hits, mode
        hits, mode = cache[key]
        selected = session.pack_passages(filter(eligible, hits), limit=limit)
        session.note(event, selected, mode)
        if selected:
            return selected
    return []


def supply(session, items, contexts, *, followup, full):
    """Prepare prompt-only data outside the write transaction.

    Never mutate the context snapshots used to detect concurrent human decisions.
    Allocate the remaining budget fairly, including the last draft in the batch.
    """
    proof = {}
    cache = {}
    for pos, item in enumerate(items):
        key = item["id"]
        proof[key] = dict(contexts[key])
        panel = review_window.panel_bounds(session._lines, item["paragraph"] - 1)
        if not followup and not panel:
            continue
        left = len(items) - pos
        allowance = (session.remaining - 100) // left
        search = full and followup
        before = session.remaining
        if "arbitration" in proof[key]:
            review_arbitration.read(session, proof[key], min(1200, allowance // 3))
            allowance -= before - session.remaining
            before = session.remaining
        limit = min(review_window.MAX_RESULT, allowance - (380 if search else 0))
        window = session.context(key, limit=limit)
        if not window and not panel:
            window = session.context(key, radius=2, limit=limit)
        if not window:
            window = session.context(key, radius=0, limit=limit)
        if window:
            proof[key]["window"] = window
        session.note(
            "auto_context",
            window["passages"] if window else [],
            "automatic" if window else "limited",
        )
        if search:
            extra = min(1500, allowance - (before - session.remaining))
            rows = _additional(session, item, window, extra, cache)
            if rows:
                proof[key]["additional"] = rows
    return proof
