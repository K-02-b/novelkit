"""Book-local, evidence-backed facts. Model output is never approved implicitly.

A single SQLite file supports incremental jobs without rewriting a whole book
on every chapter. Reads of books without a timeline never create a database.
All writes share the panel/CLI publication lock and a per-book revision.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from collections import defaultdict
from contextlib import closing, contextmanager
from pathlib import Path

from . import align, memory, signals, storage, story_history, story_tree, text

FILE = "story.sqlite3"
KINDS = {
    "identity": "身份",
    "setting": "设定",
    "relationship": "关系",
    "alias": "别名",
    "event": "事件",
    "voice": "语气",
    "preference": "校稿偏好",
}
FIELDS = {
    "subject",
    "object",
    "value",
    "chapter",
    "paragraph",
    "quote",
    "revealed",
    "until",
    "known_by",
    "known_from",
    "topic",
}
MAX_ITEMS = 50000


@contextmanager
def _database(work: Path, *, write=False):
    path = work / FILE
    if any(
        Path(str(path) + suffix).is_symlink()
        for suffix in ("", "-journal", "-wal", "-shm")
    ):
        raise memory.MemoryInputError("剧情记忆文件位置无效")
    if not write and (not path.exists() or path.stat().st_size == 0):
        yield None
        return
    if not path.exists():
        # Do not recreate a deleted book.
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        uri = path.absolute().as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            if write:
                db.execute("BEGIN IMMEDIATE")
                new = not db.execute("PRAGMA user_version").fetchone()[0]
                db.execute("""CREATE TABLE IF NOT EXISTS book (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version TEXT, learning INTEGER, viewpoint TEXT)""")
                db.execute("INSERT OR IGNORE INTO book VALUES (1,'empty',0,'')")
                db.execute("""CREATE TABLE IF NOT EXISTS facts (
                    id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE,
                    status TEXT, revealed INTEGER, payload TEXT)""")
                db.execute(
                    "CREATE INDEX IF NOT EXISTS visible ON facts(status, revealed)"
                )
                story_history.install(db)
                if new:
                    # A rejected first edit should leave a readable empty store.
                    db.execute("PRAGMA user_version=1")
                    db.commit()
                    db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("BEGIN")
            yield db
    except sqlite3.Error as exc:
        raise memory.MemoryInputError(
            "无法读写剧情记忆，请检查 story.sqlite3 和磁盘权限"
        ) from exc


def _settings(db):
    if db is None:
        return {"version": "empty", "learning": False, "viewpoint": ""}
    row = db.execute(
        "SELECT version,learning,viewpoint FROM book WHERE singleton=1"
    ).fetchone()
    if not row:
        raise memory.MemoryInputError("剧情记忆缺少版本信息")
    version, learning, viewpoint = row
    return {"version": version, "learning": bool(learning), "viewpoint": viewpoint}


def _changed(db):
    db.execute("UPDATE book SET version=?", (uuid.uuid4().hex,))


def learning_enabled(work):
    with _database(work) as db:
        return _settings(db)["learning"]


def _string(value, field, limit, optional=False):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or len(value.splitlines()) > 1
        or not (value.strip() or optional)
        or re.search(r"[\x00-\x1f\ud800-\udfff]", value)
    ):
        raise memory.MemoryInputError(f"请检查{field}，最多 {limit} 字，限单行")
    return value.strip()


def _name(value, optional=False):
    name = _string(value, "中文名称", 32, optional)
    if name and (
        not text.has_cjk(name) or name in {"他", "她", "它", "我", "你", "他们", "她们"}
    ):
        raise memory.MemoryInputError("请使用中文名称或专有称呼")
    return name


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 999999999:
        raise memory.MemoryInputError(f"请检查章号或段号，应为不小于 {minimum} 的整数")
    return value


def _paragraph(work, item, cache, side="origin"):
    chapter, pos = _number(item["chapter"]), _number(item["paragraph"], 1)
    key = chapter, side
    if key not in cache:
        path = work / f"{chapter}_{side}.txt"
        if len(cache) >= 64:
            cache.clear()
        cache[key] = (
            []
            if path.is_symlink()
            else align.split_paragraphs(text.read_text(path, ""))
        )
    lines = cache[key]
    return lines[pos - 1] if 1 <= pos <= len(lines) else ""


def _digest(line):
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _fresh(work, item, cache):
    if item["kind"] == "preference":
        return all(
            _digest(_paragraph(work, sample, cache, "translated")) == sample["digest"]
            for sample in item["samples"]
        )
    return _digest(_paragraph(work, item, cache)) == item["digest"] and all(
        _digest(_paragraph(work, source, cache)) == source["digest"]
        for source in item.get("citations", ())
    )


def review_citations(work, item, citations, seen):
    """Bind optional extra evidence to the exact source snippets shown in review.

    This step runs before accepting a model verdict. A later passage can guide
    investigation but cannot establish a fact in an earlier chapter.
    """
    from .review_window import panel_player

    if not isinstance(seen, dict):
        raise memory.MemoryInputError("缺少审核查证记录")
    cache = {}
    checked = _citations(work, item, citations, cache, seen=seen)
    # Other drafts in the same request may have exposed a neighbouring
    # player's fields. Match the actual panels, never the model's labels.
    lines = cache.get((item["chapter"], "origin"))
    if not lines or item.get("object"):  # A relationship can involve both players.
        return checked
    owner = panel_player(lines, item["paragraph"] - 1)
    for source in checked:
        if owner and source["chapter"] == item["chapter"]:
            other = panel_player(lines, source["paragraph"] - 1)
            if other and other != owner:
                raise memory.MemoryInputError("补充引句属于其他角色的面板，请核对原文")
    return checked


def _citations(work, item, citations, cache, *, seen=None):
    """Validate model quotes on read and re-check their source hashes on commit."""
    if not isinstance(citations, list) or len(citations) > 8:
        raise memory.MemoryInputError("补充原文依据最多 8 条")
    if citations and item["kind"] == "preference":
        raise memory.MemoryInputError("校稿偏好不能附加原文依据")
    result = []
    fields = {"chapter", "paragraph", "quote"}
    if seen is None:
        fields.add("digest")
    positions = {(item["chapter"], item["paragraph"])}
    for raw in citations:
        if not isinstance(raw, dict) or set(raw) != fields:
            raise memory.MemoryInputError("补充依据仅接受章号、段号和原文引句")
        chapter = _number(raw["chapter"])
        paragraph = _number(raw["paragraph"], 1)
        quote = _string(raw["quote"], "补充引句", 240)
        if chapter > item["chapter"]:
            raise memory.MemoryInputError("后文不能作为提前确认此条记忆的依据")
        position = chapter, paragraph
        if position in positions:
            raise memory.MemoryInputError("同一段落不能重复作为依据")
        positions.add(position)
        if seen is not None and not any(
            quote in excerpt for excerpt in seen.get(position, ())
        ):
            raise memory.MemoryInputError("补充依据必须来自本次审核查阅的原文")
        source = {"chapter": chapter, "paragraph": paragraph, "quote": quote}
        line = _paragraph(work, source, cache)
        digest = _digest(line)
        if seen is None and digest != raw["digest"]:
            raise storage.Conflict("补充依据已变更，请重新审核")
        if quote not in line:
            raise memory.MemoryInputError("补充引句与原文不符，请重新核对")
        result.append({**source, "digest": digest})
    return result


def _preference(raw):
    samples = raw.get("samples")
    if not isinstance(samples, list) or not 2 <= len(samples) <= 5:
        raise memory.MemoryInputError("偏好需至少两处独立校稿依据")
    checked = []
    for s in samples:
        if not isinstance(s, dict) or not re.fullmatch(
            "[a-f0-9]{64}", str(s.get("digest"))
        ):
            raise memory.MemoryInputError("无效的校稿依据")
        checked.append(
            {
                "chapter": _number(s.get("chapter")),
                "paragraph": _number(s.get("paragraph"), 1),
                "digest": s["digest"],
            }
        )
    if len({(s["chapter"], s["paragraph"]) for s in checked}) != len(checked):
        raise memory.MemoryInputError("校稿依据不能重复")
    return {
        "samples": checked,
        "before": _string(raw.get("before"), "原表达", 100),
        "after": _string(raw.get("after"), "新表达", 100, True),
    }


def _prepare(work, raw, cache, *, db=None, exclude=None, replay=None):
    if not isinstance(raw, dict) or raw.get("kind") not in tuple(KINDS):
        raise memory.MemoryInputError("请选择剧情记忆类别")
    kind = raw["kind"]
    pref = kind == "preference"
    pair = kind in ("relationship", "alias")
    chapter = _number(raw.get("chapter"))
    first = chapter + int(pref)
    revealed = _number(raw.get("revealed", first), first)
    until = raw.get("until")
    if until is not None:
        until = _number(until, revealed)
    known_from = raw.get("known_from")
    if known_from is not None:
        known_from = _number(known_from, revealed)
        if until is not None and known_from > until:
            raise memory.MemoryInputError("角色获知章不能晚于结束章")
    known = raw.get("known_by", [])
    if not isinstance(known, list) or len(known) > 20:
        raise memory.MemoryInputError("知情人最多 20 位")
    item = {
        "kind": kind,
        "chapter": chapter,
        "paragraph": _number(raw.get("paragraph"), 1),
        "quote": _string(raw.get("quote"), "原句", 240),
        "subject": _name(raw.get("subject", ""), pref),
        "object": _name(raw.get("object")) if pair else "",
        "value": _string(raw.get("value"), "简述", 240),
        "known_by": list(dict.fromkeys(_name(name) for name in known)),
        "revealed": revealed,
        "until": until,
        "known_from": known_from,
    }
    if pref:
        item.update(_preference(raw))
        if (
            chapter != max(s["chapter"] for s in item["samples"])
            or not any(
                s["chapter"] == chapter and s["paragraph"] == item["paragraph"]
                for s in item["samples"]
            )
            or item["quote"] not in _paragraph(work, item, cache, "translated")
            or not _fresh(work, item, cache)
        ):
            raise memory.MemoryInputError("校稿依据已变动，请核对译文")
        return item
    line = _paragraph(work, item, cache)
    if item["quote"] not in line:
        raise memory.MemoryInputError("引文与所选原文段落不符，请核对章号、段号和原句")
    if (
        item["subject"] not in item["quote"]
        or item["object"] not in item["quote"]
        or item["subject"] == item["object"]
    ):
        raise memory.MemoryInputError("请引用包含相关名称的原句，双方名称不可相同")
    item["digest"] = _digest(line)
    topic = _string(raw.get("topic", ""), "记忆主题", 32, True)
    if topic:
        item["topic"] = topic
    return story_history.link(
        db,
        item,
        raw,
        fresh=lambda base: _fresh(work, base, cache),
        exclude=exclude,
        replay=replay,
    )


def _signature(item):
    # Re-running an observer must not resurrect a previously rejected suggestion.
    fingerprint = (
        [item["before"].casefold(), item["after"].casefold()]
        if item["kind"] == "preference"
        else item
    )
    # A topic suggested during re-analysis is a filing hint. The same fact
    # at the same source must still match its pre-tree review decision.
    if item.get("topic") and not item.get("operation"):
        fingerprint = {k: v for k, v in item.items() if k != "topic"}
    # A supporting passage is not a new extraction. Both a citation-only
    # approval and a corrected wording must still deduplicate on reanalysis.
    if item.get("citations"):
        fingerprint = {k: v for k, v in fingerprint.items() if k != "citations"}
    return _digest(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False))


def _put(
    db, item, *, key=None, work=None, inserted_ids=None, original_fingerprint=None
):
    signature = _signature(item)
    source = db.execute(
        "SELECT fact_id FROM revision_sources WHERE fingerprint=?", (signature,)
    ).fetchone()
    if source and source[0] != key:
        if key:
            raise memory.MemoryInputError("相同的剧情记忆已存在")
        return 0
    payload = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    if item.get("operation") == "merge":
        # Older merged drafts stored the extraction fingerprint only.
        duplicate = db.execute(
            """SELECT 1 FROM facts WHERE status IN ('approved','pending','rejected')
               AND revealed=? AND payload=? AND id!=? LIMIT 1""",
            (item["revealed"], payload, key or ""),
        ).fetchone()
        if duplicate:
            if key:
                raise memory.MemoryInputError("此出处已经合并")
            return 0
    if key:
        try:
            db.execute(
                """UPDATE facts SET fingerprint=?,status='pending',revealed=?,payload=?
                          WHERE id=?""",
                (signature, item["revealed"], payload, key),
            )
            db.execute("DELETE FROM revision_sources WHERE fact_id=?", (key,))
            if original_fingerprint and original_fingerprint != signature:
                db.execute(
                    "INSERT INTO revision_sources VALUES (?, ?)",
                    (key, original_fingerprint),
                )
        except sqlite3.IntegrityError as exc:
            raise memory.MemoryInputError("相同的剧情记忆已存在") from exc
        return 1
    if item["kind"] == "preference" and work is not None:
        row = db.execute(
            "SELECT status,payload FROM facts WHERE fingerprint=?", (signature,)
        ).fetchone()
        if row and row[0] != "rejected" and not _fresh(work, json.loads(row[1]), {}):
            # Preserve the superseded decision, but let fresh samples start a new review.
            db.execute(
                "UPDATE facts SET fingerprint=NULL WHERE fingerprint=?", (signature,)
            )
    new_key = uuid.uuid4().hex
    count = db.execute(
        "INSERT OR IGNORE INTO facts VALUES (?,?,'pending',?,?)",
        (new_key, signature, item["revealed"], payload),
    ).rowcount
    if count and inserted_ids is not None:
        inserted_ids.append(new_key)
    return count


def _check_size(db):
    if db.execute("SELECT COUNT(*) FROM facts").fetchone()[0] > MAX_ITEMS:
        raise memory.MemoryInputError("本书记忆已达 5 万条上限，未保存本批")


@storage.locked()
def add_drafts(
    work: Path, drafts: list[dict], *, inserted_ids=None, on_insert=None
) -> int:
    """Publish facts and their optional completion marker in the same transaction."""
    if not drafts and on_insert is None:
        return 0
    with _database(work, write=True) as db:
        cache = {}
        keys = []

        def replay(item):
            signature = _signature(item)
            return db.execute(
                """SELECT 1 FROM facts WHERE fingerprint=?
                   UNION ALL SELECT 1 FROM revision_sources WHERE fingerprint=?""",
                (signature, signature),
            ).fetchone()

        for raw in drafts:
            item = _prepare(work, raw, cache, db=db, replay=replay)
            _put(db, item, work=work, inserted_ids=keys)
        if keys:
            _check_size(db)
            _changed(db)
        if on_insert is not None:
            on_insert(db, keys)
    if inserted_ids is not None:
        inserted_ids.extend(keys)
    return len(keys)


def _items(db, *, through=None, include_pending=False):
    if db is None:
        return []
    sql = "SELECT id,status,payload FROM facts"
    if through is None:
        rows = db.execute(sql)
    else:
        condition = (
            "status IN ('approved','pending')"
            if include_pending
            else "status='approved'"
        )
        rows = db.execute(
            sql + f" WHERE {condition} AND revealed<=? ORDER BY revealed,rowid",
            (through,),
        )
    try:
        return [
            story_history.metadata({**json.loads(raw), "id": key, "status": status})
            for key, status, raw in rows
        ]
    except (ValueError, TypeError) as exc:
        raise memory.MemoryInputError("剧情记忆格式损坏，请检查 story.sqlite3") from exc


def _snapshot(work, db):
    from . import story_clues, story_dependencies, story_progress, story_review
    from .story_audit import audit

    items = _items(db)
    cache = {}
    for item in items:
        item["stale"] = not _fresh(work, item, cache)
    anchors = {}
    cards = [
        {**c, "stale": not memory.card_valid(work, c, anchors)}
        for c in memory.load(work)["cards"]
    ]
    story_clues.attach(work, db, items)
    listed = [item for item in items if not item.get("resolved_by")]
    issues = audit(listed, cards)
    story_history.attach(db, items)
    reviews = story_review.snapshot(db, items)
    suggestions = (
        {row[0] for row in db.execute("SELECT fact_id FROM recheck_drafts")}
        if story_progress._exists(db, "recheck_drafts")
        else set()
    )
    for item in items:
        if item["id"] in suggestions:
            item["recheck_draft"] = True
        # Bind an action to the exact card the reader saw, including its
        # provenance and any intervening approve / restore cycles.
        item["revision"] = _digest(json.dumps(item, sort_keys=True, ensure_ascii=False))
    return {
        **_settings(db),
        "recheck_chapters": sorted(story_dependencies.pending(db)),
        "items": items,
        "issues": issues,
        "tree": story_tree.build(listed),
        **reviews,
    }


def book(work):
    with _database(work) as db:
        return _snapshot(work, db)


def _validate_ids(ids):
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= MAX_ITEMS
        or any(not isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise memory.MemoryInputError(f"请选择 1 至 {MAX_ITEMS} 条不同的记录")


def _change_status(work, db, action, ids, *, actor="human"):
    _validate_ids(ids)
    target = {"approve": "approved", "reject": "rejected", "restore": "pending"}[action]
    cache = {}
    for key in ids:
        row = db.execute(
            "SELECT status,payload FROM facts WHERE id=?", (key,)
        ).fetchone()
        if not row:
            raise storage.Conflict("记忆记录已变更，请刷新")
        if action == "approve" and (
            row[0] != "pending" or not _fresh(work, json.loads(row[1]), cache)
        ):
            raise storage.Conflict("仅能确认依据有效的待审记录，整批未修改")
        if action == "approve":
            item = json.loads(row[1])
            if item.get("target_id"):
                validated = story_history.link(
                    db, dict(item), item, fresh=lambda base: _fresh(work, base, cache)
                )
                if validated != item:
                    raise storage.Conflict("原版本已修改，请核对最新内容")
        elif row[0] == "approved":
            story_history.protect_children(db, key)
        story_history.record(db, key, action, actor=actor)
        db.execute("UPDATE facts SET status=? WHERE id=?", (target, key))


def _edit(work, db, body):
    key, changes = body.get("id"), body.get("changes")
    if not isinstance(key, str) or not isinstance(changes, dict) or not changes:
        raise memory.MemoryInputError("请检查修改内容")
    row = db.execute("SELECT payload FROM facts WHERE id=?", (key,)).fetchone()
    if not row:
        raise storage.Conflict("记忆记录已变更，请刷新")
    old = json.loads(row[0])
    allowed = (
        {"subject", "value", "known_by", "revealed", "until"}
        if old["kind"] == "preference"
        else FIELDS
    )
    if old.get("citations") and changes.get("citations") == []:
        allowed = allowed | {"citations"}
    if set(changes) - allowed:
        raise memory.MemoryInputError("不能修改这些字段")
    fresh = _fresh(work, old, {})
    if not fresh and not {"chapter", "paragraph", "quote"} <= changes.keys():
        raise storage.Conflict("依据已变更，请重新绑定原句")
    story_history.protect_children(db, key)
    item = _prepare(work, {**old, **changes}, {}, db=db, exclude=key)
    if item["kind"] != "preference":
        _check_source(work, item, body)
        # Keep verified supporting passages on manual wording edits. A new
        # anchor, subject or stale source requires a new decision; its earlier
        # proof remains available in the recorded pre-edit snapshot.
        if (
            fresh
            and "citations" not in changes
            and old.get("citations")
            and all(
                item[k] == old[k]
                for k in ("chapter", "paragraph", "quote", "subject", "object")
            )
        ):
            item["citations"] = old["citations"]
    story_history.record(db, key, "edit")
    _put(db, item, key=key)


def revise_draft(
    work,
    db,
    key,
    operation,
    *,
    target_id="",
    value="",
    actor="ai",
    citations=None,
    topic="",
):
    """Revise the proposed wording, link or proof before an atomic approval."""
    if operation not in (
        "correct",
        "update",
        "append",
        "archive",
        "merge",
        "approve",
        "separate",
    ):
        raise memory.MemoryInputError("请选择有效的审核操作")
    if not isinstance(key, str) or not isinstance(target_id, str):
        raise memory.MemoryInputError("请选择有效的剧情记忆")
    row = db.execute(
        "SELECT payload, fingerprint FROM facts WHERE id=? AND status='pending'", (key,)
    ).fetchone()
    if not row or (
        actor == "ai"
        and db.execute(
            "SELECT 1 FROM fact_history WHERE fact_id=? AND actor='human' LIMIT 1",
            (key,),
        ).fetchone()
    ):
        raise storage.Conflict("仅能处理未经人工操作的待审草稿")
    raw = json.loads(row[0])
    cache = {}
    if raw["kind"] == "preference" or not _fresh(work, raw, cache):
        raise storage.Conflict("此草稿无法修订，请核对原文和类别")
    proposal = dict(raw)
    if operation == "approve":
        if not citations or target_id or value:
            raise memory.MemoryInputError("补充依据不能改变原记录的内容和关联")
    elif operation == "correct":
        if target_id or raw.get("target_id") or value == "":
            raise memory.MemoryInputError("仅能修正独立草稿的事实说明")
    elif operation == "separate":
        topic = _string(topic, "独立主题", 32)
        if (
            target_id
            or raw.get("target_id")
            or value
            or topic == raw.get("topic")
            or not story_history.public_state(raw)
        ):
            raise memory.MemoryInputError("独立保留只允许调整新草稿的主题")
        if db.execute(
            """SELECT 1 FROM facts WHERE status!='rejected' AND id!=?
               AND json_extract(payload,'$.kind')=? AND json_extract(payload,'$.subject')=?
               AND json_extract(payload,'$.object')=? AND json_extract(payload,'$.topic')=? LIMIT 1""",
            (key, raw["kind"], raw["subject"], raw["object"], topic),
        ).fetchone():
            raise storage.Conflict("新主题已有记录，请核对是否重复")
        proposal["topic"] = topic
    else:
        if raw.get("target_id") and (
            raw["target_id"] != target_id or raw["operation"] != operation
        ):
            raise storage.Conflict("已有版本关联，不可自动更换目标或操作")
        if operation == "merge" and value != "":
            raise memory.MemoryInputError("合并出处不能改变原事实")
        proposal.update(operation=operation, target_id=target_id)
    if value != "":
        summary = _string(value, "修订简述", 240)
        if not text.has_cjk(summary) or (
            operation == "correct" and summary == raw["value"]
        ):
            raise memory.MemoryInputError("请提供修订后的中文简述")
        proposal["value"] = summary

    # Revalidate the original quote, identity, scope, chronology, live target,
    # and its source hash. Do not accept arbitrary fields from model output.
    item = _prepare(work, proposal, cache, db=db, exclude=key)
    if citations:
        # Only the review path can supply additional proof. The model and
        # create/edit endpoints do not own the saved paragraph hashes.
        item["citations"] = _citations(work, item, citations, cache)
    elif raw.get("citations"):
        item["citations"] = raw["citations"]
    if (
        actor == "ai"
        and operation != "separate"
        and item.get("topic", "") != raw.get("topic", "")
    ):
        raise storage.Conflict("不能自动跨主题关联记忆")
    if raw.get("target_id") and item["target_digest"] != raw.get("target_digest"):
        raise storage.Conflict("原版本已修改，请重新核实")
    if item == raw:
        return None, None
    action = "cite" if operation == "approve" else operation
    story_history.record(db, key, action, actor=actor)
    _put(db, item, key=key, original_fingerprint=row[1])
    return tuple(row)


def undo_revision(db, key, payload, fingerprint, *, actor="ai"):
    """Restore the exact extraction after the caller has undone its approval."""
    row = db.execute(
        """SELECT f.payload, f.fingerprint, r.fingerprint FROM facts f
           LEFT JOIN revision_sources r ON r.fact_id=f.id
           WHERE f.id=? AND f.status='pending'""",
        (key,),
    ).fetchone()
    if not row:
        raise storage.Conflict("草稿状态已变更，无法撤销修订")
    current = json.loads(row[0])
    merged = current.get("operation") == "merge"
    # A citation-only approval retains its extraction fingerprint, as did
    # merged rows before revision_sources was introduced.
    original = row[2]
    if original is None and (
        merged or current.get("citations") or row[1] == fingerprint
    ):
        original = row[1]
    before = db.execute(
        """SELECT before FROM fact_history WHERE fact_id=?
           AND actor!='organize'
           AND action NOT IN ('approve','reject','restore') ORDER BY seq DESC LIMIT 1""",
        (key,),
    ).fetchone()
    if (
        not original
        or original != fingerprint
        or not before
        or (json.loads(before[0]) != {**json.loads(payload), "status": "pending"})
    ):
        raise storage.Conflict("草稿已修改，请重新核对版本")
    story_history.record(db, key, "unmerge" if merged else "undo_revision", actor=actor)
    try:
        db.execute(
            "UPDATE facts SET payload=?,fingerprint=? WHERE id=?",
            (payload, fingerprint, key),
        )
        db.execute("DELETE FROM revision_sources WHERE fact_id=?", (key,))
    except sqlite3.IntegrityError as exc:
        raise storage.Conflict("原有记忆已被重新提取，无法撤销修订") from exc


def merge_draft(work, db, key, target_id, *, actor="human"):
    return revise_draft(work, db, key, "merge", target_id=target_id, actor=actor)


def unmerge_draft(db, key, payload, fingerprint, *, actor="human"):
    return undo_revision(db, key, payload, fingerprint, actor=actor)


def _check_source(work, item, body):
    revision = body.get("chapter_version")
    if not revision:
        raise memory.MemoryInputError("请重新载入原文再保存")
    storage.check_version(work, item["chapter"], revision)


def _check_revisions(work, db, body, version):
    action = body.get("action")
    expected = body.get("expected")
    if expected is None or action not in ("approve", "reject", "restore", "edit"):
        if version != body.get("version"):
            raise storage.Conflict("剧情记忆已更新，请刷新后重试")
        return
    ids = [body.get("id")] if action == "edit" else body.get("ids")
    if not (
        isinstance(expected, dict)
        and isinstance(ids, list)
        and 1 <= len(ids) <= MAX_ITEMS
        and all(isinstance(k, str) for k in ids)
        and set(ids) == expected.keys()
        and body.get("version")
    ):
        raise storage.Conflict("记忆版本无效，请刷新后重试")
    current = {
        item["id"]: item["revision"]
        for item in _snapshot(work, db)["items"]
        if item["id"] in expected
    }
    if current != expected:
        raise storage.Conflict("所选记录已变更，请核对最新内容后重试")


@storage.locked()
def update(work, body):
    from . import story_dependencies

    with _database(work, write=True) as db:
        current = _settings(db)
        _check_revisions(work, db, body, current["version"])
        action = body.get("action")
        if action in ("approve", "reject", "restore"):
            ids = body.get("ids")
            _validate_ids(ids)
            before = story_dependencies.items(db, ids)
            _change_status(work, db, action, ids)
            story_dependencies.changed(
                work, db, before, story_dependencies.items(db, ids)
            )
        elif action == "undo_review":
            from . import story_review

            story_review.undo(work, db, body.get("batch_id"))
        elif action == "edit":
            if not isinstance(body.get("id"), str):
                raise memory.MemoryInputError("请检查修改内容")
            before = story_dependencies.items(db, [body["id"]])
            _edit(work, db, body)
            story_dependencies.changed(
                work, db, before, story_dependencies.items(db, before)
            )
        elif action == "create":
            raw = body.get("item")
            if not isinstance(raw, dict) or raw.get("kind") == "preference":
                raise memory.MemoryInputError("请填写剧情记忆")
            item = _prepare(work, raw, {}, db=db)
            _check_source(work, item, body)
            keys = []
            if not _put(db, item, inserted_ids=keys):
                raise memory.MemoryInputError("此条记忆已存在，请在列表中核对")
            story_history.record(db, keys[0], "create")
            _check_size(db)
            story_dependencies.changed(work, db, {}, story_dependencies.items(db, keys))
        elif action == "settings":
            learning = body.get("learning", current["learning"])
            if type(learning) is not bool:
                raise memory.MemoryInputError("请选择是否学习校稿偏好")
            name = _name(body.get("viewpoint", current["viewpoint"]), True)
            db.execute("UPDATE book SET learning=?,viewpoint=?", (learning, name))
        elif action == "clear_history":
            from . import preferences

            preferences.clear(work)
        else:
            raise memory.MemoryInputError("未知的剧情记忆操作")
        _changed(db)
        return _snapshot(work, db)


def _visible(items, number, viewpoint):
    return story_history.visible(items, number, viewpoint)


def select(work, number, source, nearby, active, *, ambiguous=()):
    """Use exact names and one hop of verified aliases, never inferred graph closure."""
    with _database(work) as db:
        if db is None:
            return []
        viewpoint = _settings(db)["viewpoint"]
        items = list(_visible(_items(db, through=number), number, viewpoint))

    cache = {}
    names = source + "\n" + nearby
    owners = defaultdict(set)
    for card in active:
        for alias in memory.names(card):
            owners[alias].add(card["name"])
    for item in items:
        if item["kind"] == "alias":
            owners[item["object"]].add(item["subject"])

    # Keep the original spelling for a direct mention. Never connect two
    # characters just because they happen to share a nickname.
    direct = {card["name"] for card in active if memory.matched([card], source)}
    related = {card["name"] for card in active}
    for item in items:
        if item["kind"] != "alias":
            continue
        alias = item["object"]
        if (
            alias not in ambiguous
            and alias in names
            and len(owners[alias]) == 1
            and _fresh(work, item, cache)
        ):
            related.add(item["subject"])
            if alias in source:
                direct.add(item["subject"])

    preferences = defaultdict(set)
    for item in items:
        if item["kind"] != "preference" or not _fresh(work, item, cache):
            continue
        subject = item["subject"]
        if not subject or subject in names or subject in related:
            preferences[item["before"].casefold(), subject].add(
                item["after"].casefold()
            )

    # A scoped preference can conflict with either a global rule or another
    # variant in the same scope. Two named characters can have different styles.
    conflicts = set()
    for (before, subject), variants in list(preferences.items()):
        if len(variants | preferences.get((before, ""), set())) > 1:
            conflicts.update({(before, ""), (before, subject)})

    priorities = {
        "identity": 6,
        "alias": 5,
        "relationship": 4,
        "voice": 3,
        "setting": 2,
        "event": 1,
        "preference": 0,
    }

    terms = signals.phrases(source)
    candidates = []
    for item in items:
        kind, subject, obj = item["kind"], item["subject"], item["object"]
        if kind == "alias" and (obj in ambiguous or len(owners[obj]) != 1):
            continue
        people = [name for name in (subject, obj) if name]
        if people and not any(n in names or n in related for n in people):
            continue
        if kind == "preference" and (item["before"].casefold(), subject) in conflicts:
            continue
        hits = sum(n in source or n in direct for n in people)
        overlap = story_tree.relevance(item, terms) if people else 0
        core = kind in ("identity", "alias")
        rank = (
            hits,
            core,
            overlap,
            priorities[kind],
            item["revealed"],
            item["paragraph"],
        )
        matched = [name for name in people if name in names or name in related]
        candidates.append((rank, item, matched))

    result, seen = [], set()
    num_preferences = 0
    per_name = defaultdict(int)
    for rank, item, matched in sorted(
        candidates, key=lambda pair: pair[0], reverse=True
    ):
        key = item["kind"], item["subject"], item["object"], item["value"]
        pref = item["kind"] == "preference"
        if key in seen or (pref and num_preferences >= 3):
            continue
        # Charge matches to the names actually present, including the object
        # of a relationship. Extra slots need cues beyond a single name.
        limit = 6 if rank[0] >= 2 or rank[2] else 3
        if not pref and any(per_name[name] >= limit for name in matched):
            continue
        if _fresh(work, item, cache):
            seen.add(key)
            result.append({**item, "viewpoint": viewpoint})
            if not pref:
                for name in matched:
                    per_name[name] += 1
            num_preferences += int(pref)
            if len(result) >= 12:
                break
    return result


def prompt_record(item):
    """Only the approved summary and citation go to the model, never edit logs."""
    fields = {
        "类别": KINDS[item["kind"]],
        "名称": item["subject"],
        "关联": item["object"],
        "内容": item["value"],
        "依据章段": [item["chapter"], item["paragraph"]],
        "自第几章生效": item["revealed"],
        "当前视角": item.get("viewpoint", ""),
    }
    return {k: v for k, v in fields.items() if v != "" and v != []}
