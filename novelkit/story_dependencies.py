"""Book-local dependency edges and a durable, coalescing queue for later chapters.

Only observer checkpoints are eligible. Lexical matches can suggest a recheck,
never change a fact or a translation. Callers own the SQLite write transaction.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from zlib import crc32

from . import memory, signals, story, story_history, story_progress, story_tools


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS observer_reads(
        fact_id TEXT, chapter INTEGER, PRIMARY KEY(fact_id,chapter))""")
    db.execute("CREATE INDEX IF NOT EXISTS reads_chapter ON observer_reads(chapter)")
    db.execute("""CREATE TABLE IF NOT EXISTS observer_cues(
        chapter INTEGER PRIMARY KEY, digest TEXT NOT NULL, mask BLOB NOT NULL,
        topics TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS observer_rechecks(
        chapter INTEGER, fact_id TEXT, token TEXT NOT NULL,
        PRIMARY KEY(chapter,fact_id))""")


def items(db, ids):
    """Read a bounded set, including rejected rows, without rebuilding the tree."""
    result = {}
    for key in ids:
        row = db.execute(
            "SELECT status,payload FROM facts WHERE id=?", (key,)
        ).fetchone()
        if row:
            result[key] = story_history.metadata(
                {**json.loads(row[1]), "id": key, "status": row[0]}
            )
    return result


def pending(db):
    if not story_progress._exists(db, "observer_rechecks"):
        return {}
    queue = defaultdict(dict)
    for chapter, key, token in db.execute(
        "SELECT chapter,fact_id,token FROM observer_rechecks ORDER BY chapter,fact_id"
    ):
        queue[chapter][key] = token
    return dict(queue)


def finish(db, chapter, tokens):
    """An older model response cannot consume a newer invalidation."""
    if story_progress._exists(db, "observer_rechecks"):
        db.executemany(
            "DELETE FROM observer_rechecks WHERE chapter=? AND fact_id=? AND token=?",
            ((chapter, key, token) for key, token in tokens.items()),
        )


def _queue(db, chapter, keys):
    db.executemany(
        "INSERT OR REPLACE INTO observer_rechecks VALUES (?,?,?)",
        ((chapter, key, uuid.uuid4().hex) for key in keys),
    )


# A fixed 4 KiB negative filter avoids rereading all manuscripts for each review.
# Collisions are harmless: candidates still have to match the actual source.
_BYTES = 4096


def _mask(terms):
    mask = bytearray(_BYTES)
    for term in terms:
        byte, bit = divmod(crc32(term.encode()) % (_BYTES * 8), 8)
        mask[byte] |= 1 << bit
    return int.from_bytes(mask, "little")


def _topics(db, chapter):
    """Index explicit topics, not the broad legacy identity/setting nodes."""
    result = defaultdict(list)
    for key, payload in db.execute(
        "SELECT id,payload FROM facts WHERE status IN ('pending','approved') AND revealed=?",
        (chapter,),
    ):
        item = json.loads(payload)
        if item.get("topic") and item["chapter"] == chapter:
            result[story_history.metadata({**item, "id": key})["node_id"]].append(key)
    return result


def _index(db, chapter, digest, source):
    mask = _mask(signals.phrases(source))
    topics = _topics(db, chapter)
    db.execute(
        "INSERT OR REPLACE INTO observer_cues VALUES (?,?,?,?)",
        (chapter, digest, mask.to_bytes(_BYTES, "little"), json.dumps(topics)),
    )
    return mask, topics


def record_reads(db, chapter, ids, *, work=None):
    """Additional lookups during review never replace extraction dependencies."""
    if not ids:
        return
    if not any(
        story_progress._exists(db, table)
        and db.execute(f"SELECT 1 FROM {table} WHERE chapter=?", (chapter,)).fetchone()
        for table in ("observer_chapters", "observer_cues")
    ) and (work is None or chapter not in _completed(work, db)):
        return
    _install(db)
    db.executemany(
        "INSERT OR IGNORE INTO observer_reads VALUES (?,?)",
        ((key, chapter) for key in ids),
    )


def record(work, db, chapter, digest, shown, source):
    """Replace edges only on successful publication, even for zero-draft chapters."""
    _install(db)
    _index(db, chapter, digest, source)
    db.execute("DELETE FROM observer_reads WHERE chapter=?", (chapter,))
    db.execute("DELETE FROM observer_rechecks WHERE chapter=?", (chapter,))
    db.executemany(
        "INSERT INTO observer_reads VALUES (?,?)", ((key, chapter) for key in shown)
    )
    # A user can approve, edit or ignore a hint between lookup and publication.
    # There was no edge for changed() to follow yet, so compare again here.
    current = items(db, shown)
    cache = {}
    _queue(
        db,
        chapter,
        (
            key
            for key, row in shown.items()
            if row != current.get(key) or not story._fresh(work, row, cache)
        ),
    )


def _terms(row):
    name = row["subject"]
    exact = {
        term
        for term in (row["object"], row["topic"])
        if len(term) >= 2 and term not in name
    }
    detail = row["value"].replace(name, " ").strip(" 是的。")
    if 2 <= len(detail) <= 3:
        exact.add(detail)
    return exact, signals.phrases(detail)


def related(row, text):
    """A protagonist's name alone is never a lexical dependency."""
    name = row["subject"]
    if not name or name not in text:
        return False
    exact, terms = _terms(row)
    other = text.replace(name, " ")
    if any(term in other for term in exact):
        return True
    hits = 0
    for term in terms:
        if term in other:
            hits += 1
            if hits >= 2:
                return True
    return False


def _query(row):
    exact, terms = _terms(row)
    detail = _mask(terms) if len(terms) >= 2 else 0
    # Two different terms might happen to hit one bit.
    required = 1 if detail.bit_count() < len(terms) else 2
    return (
        _mask(signals.phrases(row["subject"])),
        [_mask(signals.phrases(term)) for term in exact],
        detail,
        required,
    )


def _possible(mask, query):
    name, exact, detail, required = query
    return (mask & name) == name and (
        any((mask & term) == term for term in exact)
        or (mask & detail).bit_count() >= required
    )


def _completed(work, db):
    from . import observer

    try:
        completed = {int(k): v for k, v in observer._progress(work).items()}
    except (OSError, memory.MemoryInputError):
        # Corrupt/missing legacy progress must not prevent a human decision.
        completed = {}
    if story_progress._exists(db, "observer_chapters"):
        completed.update(db.execute("SELECT chapter,digest FROM observer_chapters"))
    return completed


def _source(work, chapter, digest):
    from . import observer

    try:
        actual, source = observer._source(work, chapter)
    except (OSError, memory.MemoryInputError):
        return None
    return source if actual == digest else None


def changed(work, db, before, after):
    """Invalidate only later analyses that used (or strongly match) this change."""
    viewpoint = story._settings(db)["viewpoint"]
    changes = [
        key for key in before.keys() | after.keys() if before.get(key) != after.get(key)
    ]
    if changes and story_progress._exists(db, "observer_cues"):
        # Edits can move a fact to another chapter or change its topic.
        for number in {
            rows[key]["chapter"]
            for rows in (before, after)
            for key in changes
            if key in rows
        }:
            db.execute(
                "UPDATE observer_cues SET topics=? WHERE chapter=?",
                (json.dumps(_topics(db, number)), number),
            )
    candidates = []
    for key in changes:
        # Consider both sides: removing a fact can invalidate a past analysis
        # just as approving it can supply previously missing information.
        for row in (before.get(key), after.get(key)):
            if row and story_tools._eligible(
                row, row.get("known_from") or row["revealed"], viewpoint
            ):
                candidates.append((row, _query(row)))
    if not candidates:
        return
    earliest = min(row["revealed"] for row, _ in candidates)
    chapters = _completed(work, db)
    if not chapters or max(chapters) <= earliest:
        return
    _install(db)
    reads = defaultdict(set)
    for key in {row["id"] for row, _ in candidates}:
        for (number,) in db.execute(
            "SELECT chapter FROM observer_reads WHERE fact_id=?", (key,)
        ):
            reads[number].add(key)
    cache = {}
    for number, digest in chapters.items():
        if number <= earliest:
            continue
        relevant = [
            (row, query)
            for row, query in candidates
            if story_tools._eligible(row, number - 1, viewpoint)
            and (row["until"] is None or row["until"] >= number)
        ]
        if not relevant:
            continue
        stored = db.execute(
            "SELECT mask,topics FROM observer_cues WHERE chapter=? AND digest=?",
            (number, digest),
        ).fetchone()
        source = None
        if stored:
            mask = int.from_bytes(stored[0], "little")
            topics = json.loads(stored[1])
        else:
            # Existing .observer.json completions have no recorded model reads.
            # Index each matching source once, lazily, without re-extracting it.
            source = _source(work, number, digest)
            if source is None:
                continue
            mask, topics = _index(db, number, digest, source)
        matches = set()
        for row, query in relevant:
            key = row["id"]
            if key in matches:
                continue
            linked = topics.get(row["node_id"], []) if row["topic"] else []
            if key in reads[number] or any(
                other["id"] != key
                and story_tools._eligible(other, number, viewpoint)
                and story._fresh(work, other, cache)
                for other in items(db, linked).values()
            ):
                matches.add(key)
            elif _possible(mask, query):
                if source is None:
                    source = _source(work, number, digest) or ""
                if related(row, source):
                    matches.add(key)
        if matches:
            _queue(db, number, matches)
