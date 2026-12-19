"""Book-local translation decisions. Neither story facts nor glossaries are migrated.

The planner owns its truth, citations, candidates and decisions. Only active rules
are eligible for rendering by the translation pipeline.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import uuid
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import align, memory, storage, story, term_planning, text

FILE = "translation_plans.sqlite3"
KINDS = ("character", "term")
Error = memory.MemoryInputError
_MAX = 999999999


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@contextmanager
def _database(work: Path, *, write=False):
    path = work / FILE
    if (
        work.is_symlink()
        or not work.is_dir()
        or any(
            Path(str(path) + suffix).is_symlink()
            for suffix in ("", "-journal", "-wal", "-shm")
        )
    ):
        raise Error("翻译规划存储位置无效")
    if not path.exists():
        if not write:
            yield None
            return
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        uri = path.absolute().as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            # A concurrent first read may precede the initial schema commit.
            if not write and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                yield None
                return
            if write:
                db.execute("""CREATE TABLE IF NOT EXISTS plans(
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, signature TEXT NOT NULL,
                    status TEXT NOT NULL, content TEXT NOT NULL, model TEXT NOT NULL,
                    manual INTEGER NOT NULL, review TEXT, updated TEXT NOT NULL)""")
                db.execute(
                    """CREATE INDEX IF NOT EXISTS plan_signatures ON plans(kind,signature)"""
                )
                db.execute("""CREATE TABLE IF NOT EXISTS revisions(
                    id TEXT NOT NULL, signature TEXT NOT NULL, previous TEXT NOT NULL)""")
                db.execute(
                    "CREATE INDEX IF NOT EXISTS past_signatures ON revisions(signature)"
                )
                db.execute("""CREATE TABLE IF NOT EXISTS checkpoints(
                    kind TEXT NOT NULL, entity TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY(kind,entity))""")
                db.execute("CREATE TABLE IF NOT EXISTS metadata(version TEXT NOT NULL)")
                if not db.execute("SELECT 1 FROM metadata").fetchone():
                    db.execute("INSERT INTO metadata VALUES ('empty')")
                    db.commit()
                    db.execute("BEGIN IMMEDIATE")
            yield db
    except (sqlite3.Error, json.JSONDecodeError) as exc:
        raise Error("无法读取或保存本书翻译规划，请检查存储文件") from exc


def _version(db):
    return db.execute("SELECT version FROM metadata").fetchone()[0] if db else "empty"


def _touch(db):
    db.execute("UPDATE metadata SET version=?", (uuid.uuid4().hex,))


def _field(value, label, size, *, required=False):
    return story._string(value, label, size, optional=not required)


def _array(value, label, limit, *, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= limit:
        raise Error(f"{label}应为 {minimum} 至 {limit} 条")
    return value


def _name(value):
    name = _field(value, "对象名称", 64, required=True)
    if not text.has_cjk(name) or name in {
        "我",
        "他",
        "她",
        "它",
        "你",
        "您",
        "他们",
        "她们",
        "它们",
        "我们",
        "你们",
        "大家",
        "自己",
    }:
        raise Error("请用中文专名或称呼，不能把代词作为规划对象")
    return name


def _bounds(rule):
    return (
        (rule["start"], rule["start_paragraph"] or 1),
        (
            rule["end"] if rule["end"] is not None else _MAX,
            rule["end_paragraph"] or _MAX,
        ),
    )


def _overlap(a, b):
    first, last = _bounds(a)
    other_first, other_last = _bounds(b)
    return first <= other_last and last >= other_first


def _rule(raw, kind):
    if not isinstance(raw, dict):
        raise Error("请填写翻译指令")
    rule = {"start": story._number(raw.get("start"))}
    for name in ("end", "start_paragraph", "end_paragraph"):
        value = raw.get(name)
        rule[name] = None if value is None else story._number(value, int(name != "end"))
    first, last = _bounds(rule)
    if last < first or (rule["end_paragraph"] and rule["end"] is None):
        raise Error("请检查指令起止章段，结束段需要指定结束章")
    rule.update(
        viewpoint=_field(raw.get("viewpoint", ""), "视角", 32),
        scene=_field(raw.get("scene", ""), "场景条件", 120),
        instruction=_field(
            raw.get("instruction", ""), "翻译指令", 400, required=kind == "character"
        ),
    )
    if kind == "term":
        if any(
            rule[k] for k in ("scene", "viewpoint", "start_paragraph", "end_paragraph")
        ):
            raise Error("术语译名按章生效，请用语境区分义项")
        rule["translation"] = term_planning.english(raw.get("translation"))
    return rule


def _cite(work, raw, cache):
    if not isinstance(raw, dict):
        raise Error("引文格式无效")
    item = {
        "chapter": story._number(raw.get("chapter")),
        "paragraph": story._number(raw.get("paragraph"), 1),
        "quote": _field(raw.get("quote"), "原文引句", 240, required=True),
    }
    line = story._paragraph(work, item, cache)
    if item["quote"] not in line:
        raise Error("规划引句与所选原文段落不符，请核对出处")
    item["digest"] = story._digest(line)
    return item


def validate(work, kind, raw, *, manual=False):
    """Untrusted input can propose free-form attributes, never its own authority."""
    if kind not in KINDS or not isinstance(raw, dict):
        raise Error("请选择有效的规划类别")
    is_term = kind == "term"
    name = (term_planning.term if is_term else _name)(raw.get("entity"))
    aliases = list(
        dict.fromkeys(
            _name(s)
            for s in _array(raw.get("aliases", []), "别名", 0 if is_term else 12)
            if s != name
        )
    )
    cache = {}
    evidence = [
        _cite(work, item, cache)
        for item in _array(
            raw.get("evidence", []), "原文出处", 12, minimum=0 if manual else 1
        )
    ]
    if evidence and not any(
        n in e["quote"] for e in evidence for n in [name, *aliases]
    ):
        raise Error("至少一处引文须含原词、人物名或别名")
    rules = [
        _rule(r, kind) for r in _array(raw.get("rules"), "翻译指令", 16, minimum=1)
    ]
    for i, rule in enumerate(rules):
        for other in rules[:i]:
            if _overlap(rule, other) and all(
                rule[k] == other[k] for k in ("scene", "viewpoint")
            ):
                raise Error("相同视角和场景的翻译指令不能重叠，请合并或调整章段")
    extra = {}
    if is_term:
        context = _field(raw.get("context", ""), "语境", 120)
        attribute = context or "固定译名"
        alternatives = []
        for other in _array(raw.get("alternatives", []), "备选译名", 8):
            if not isinstance(other, dict):
                raise Error("请检查备选译名和取舍依据")
            alternatives.append(
                {
                    "translation": term_planning.english(other.get("translation")),
                    "reason": _field(other.get("reason", ""), "取舍依据", 400),
                }
            )
        extra.update(context=context, alternatives=alternatives)
    else:
        attribute = _field(raw.get("attribute"), "属性", 64, required=True)
    return {
        **extra,
        "entity": name,
        "aliases": aliases,
        "attribute": attribute,
        "truth": _field(
            raw.get("truth"), "术语含义" if is_term else "属性内容", 600, required=True
        ),
        "established_from": story._number(
            raw.get("established_from", rules[0]["start"])
        ),
        "revealed_at": story._number(raw.get("revealed_at", rules[0]["start"])),
        "reason": _field(raw.get("reason", ""), "规划理由", 400),
        "evidence": evidence,
        "rules": rules,
    }


@lru_cache(maxsize=1024)
def _digests(path, revision):
    """Share only immutable hashes across translations, never manuscript text."""
    return tuple(
        story._digest(line) for line in align.split_paragraphs(text.read_text(path, ""))
    )


def _fresh(work, record, cache):
    for e in record["evidence"]:
        chapter = e["chapter"]
        if chapter not in cache:
            path = work / f"{chapter}_origin.txt"
            try:
                info = path.lstat()
            except FileNotFoundError:
                return False
            if not stat.S_ISREG(info.st_mode):
                return False
            revision = (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
            cache[chapter] = _digests(path.absolute(), revision)
        pos = e["paragraph"]
        if (
            not 1 <= pos <= len(cache[chapter])
            or cache[chapter][pos - 1] != e["digest"]
        ):
            return False
    return True


def _records(db, kind=None, *, approved=False):
    if db is None:
        return []
    sql = (
        "SELECT id,kind,status,content,model,manual,review,updated FROM plans WHERE 1=1"
    )
    if kind:
        sql += " AND kind=?"
    if approved:
        sql += " AND status='approved'"
    return [
        {
            **json.loads(raw),
            "id": key,
            "kind": k,
            "status": state,
            "model": model,
            "manual": bool(manual),
            "review": json.loads(review) if review else None,
            "at": at,
        }
        for key, k, state, raw, model, manual, review, at in db.execute(
            sql + " ORDER BY rowid", (kind,) if kind else ()
        )
    ]


def _authority(item, catalog):
    if item["kind"] == "term":
        return term_planning.blocked(catalog.get(item["entity"]), item)
    return ""


def _conflict(item, others, catalog):
    blocked = _authority(item, catalog)
    if blocked:
        return blocked
    for other in others:
        if other["id"] == item.get("id"):
            continue
        if item["kind"] == "term":
            if (
                item["context"]
                and other["context"]
                and item["context"] != other["context"]
            ):
                continue
        elif other["attribute"] != item["attribute"]:
            continue
        if any(
            _overlap(a, b)
            and a["scene"] == b["scene"]
            and a["viewpoint"] == b["viewpoint"]
            for a in item["rules"]
            for b in other["rules"]
        ):
            label = "该术语" if item["kind"] == "term" else "该属性"
            return label + "已有生效规划，请先停用旧版或调整适用范围"
    return ""


def _key(item):
    return item["kind"], item["entity"]


def _approved(work, db, kind, catalog):
    result = defaultdict(list)
    cache = {}
    for item in _records(db, kind, approved=True):
        if not _authority(item, catalog) and _fresh(work, item, cache):
            result[_key(item)].append(item)
    return result


def active(work, kind="character"):
    with _database(work) as db:
        if (
            not db
            or not db.execute(
                "SELECT 1 FROM plans WHERE kind=? AND status='approved' LIMIT 1",
                (kind,),
            ).fetchone()
        ):
            return []
        catalog = term_planning.catalog(work) if kind == "term" else {}
        grouped = _approved(work, db, kind, catalog)
    # When old evidence or a glossary reverts, two previously disjoint
    # decisions can become eligible again. Never resolve this by row order.
    return [
        r
        for group in grouped.values()
        for r in group
        if not _conflict(r, group, catalog)
    ]


def checkpoints(work, kind):
    with _database(work) as db:
        if db is None:
            return {}
        return dict(
            db.execute("SELECT entity,digest FROM checkpoints WHERE kind=?", (kind,))
        )


def proposal(row):
    """Fields a reviewer can inspect, excluding database keys and past decisions."""
    data = {
        k: row[k]
        for k in (
            "entity",
            "aliases",
            "attribute",
            "truth",
            "established_from",
            "revealed_at",
            "rules",
            "reason",
            "context",
            "alternatives",
        )
        if k in row
    }
    data["evidence"] = [
        {k: e[k] for k in ("chapter", "paragraph", "quote")} for e in row["evidence"]
    ]
    return data


def _signature(kind, data):
    # Changes to a rationale do not turn a rejected proposal into a new one.
    return story._digest(
        _json([kind, {k: v for k, v in data.items() if k != "reason"}])
    )


def _write(
    db,
    key,
    kind,
    data,
    *,
    model="",
    manual=False,
    review=None,
    status="pending",
    at=None,
):
    db.execute(
        """INSERT INTO plans VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET signature=excluded.signature,
               status=excluded.status,content=excluded.content,model=excluded.model,
               manual=excluded.manual,review=excluded.review,updated=excluded.updated""",
        (
            key,
            kind,
            _signature(kind, data),
            status,
            _json(data),
            model,
            int(manual),
            _json(review) if review else None,
            at or datetime.now().isoformat(timespec="seconds"),
        ),
    )


@storage.locked()
def publish(work, *, kind, model, plans, completed, reviews=None, on_insert=None):
    """Commit a complete batch and progress together. Never replace previous decisions."""
    if (
        kind not in KINDS
        or not isinstance(completed, dict)
        or any(
            not isinstance(key, str)
            or not isinstance(digest, str)
            or len(digest.encode()) > 16384
            for key, digest in completed.items()
        )
    ):
        raise Error("规划进度格式无效")
    if reviews is not None and len(reviews) != len(plans):
        raise Error("审核结果与本批规划不符")
    with _database(work, write=True) as db:
        catalog = term_planning.catalog(work) if kind == "term" and reviews else {}
        approved = _approved(work, db, kind, catalog) if reviews else {}
        reserved = {
            (_key(r), r["attribute"])
            for r in (_records(db, kind) if reviews else ())
            if r["manual"] or r["status"] == "rejected"
        }
        added = []
        for i, raw in enumerate(plans):
            record = validate(work, kind, raw)
            signature = _signature(kind, record)
            if db.execute(
                """SELECT 1 FROM plans WHERE signature=?
                          UNION ALL SELECT 1 FROM revisions WHERE signature=?""",
                (signature, signature),
            ).fetchone():
                continue
            state, review = "pending", None
            key = uuid.uuid4().hex
            if reviews:
                item = {**record, "kind": kind, "id": key}
                group = approved[_key(item)]
                blocked = _conflict(item, group, catalog)
                if kind == "term" and any(
                    e["context"] in ("", item["context"])
                    and any(r["translation"] != e["translation"] for r in item["rules"])
                    for e in catalog.get(item["entity"], {}).get("entries", [])
                ):
                    blocked = blocked or "与已有译名不同，请人工核对后再确认。"
                if (_key(item), item["attribute"]) in reserved:
                    blocked = blocked or "该项已有人工决定，请核对后再确认。"
                review = _review(item, reviews[i], blocked)
                if review["decision"] == "approve":
                    state = "approved"
                    group.append(item)
            _write(db, key, kind, record, model=model, review=review, status=state)
            added.append(
                {
                    "id": key,
                    "entity": record["entity"],
                    "attribute": record["attribute"],
                }
            )
        db.executemany(
            "INSERT OR REPLACE INTO checkpoints VALUES (?,?,?)",
            ((kind, name, token) for name, token in completed.items()),
        )
        if added:
            # Journal only actual inserts, atomically with the generation checkpoint.
            if on_insert:
                on_insert(db, kind, added)
            _touch(db)
    return len(added)


def _review(item, verdict, blocked):
    reason = _field(verdict.get("reason", ""), "复核理由", 240)
    risk = blocked
    if any(
        not any(
            alias in e["quote"] and item["entity"] in e["quote"]
            for e in item["evidence"]
        )
        for alias in item["aliases"]
    ):
        risk = risk or "缺少别名与本名同时出现的引文，请核对指代。"
    first_evidence = min(e["chapter"] for e in item["evidence"])
    if any(
        r["start"] < max(item["established_from"], item["revealed_at"], first_evidence)
        or r["start_paragraph"]
        or r["end_paragraph"]
        or r["scene"]
        or r["viewpoint"]
        for r in item["rules"]
    ):
        risk = risk or "涉及提前用词、段落或特定视角与场景，请人工核对。"
    if risk or not reason or verdict.get("decision") != "approve":
        return {"decision": "pending", "reason": risk or reason or "请人工核对。"}
    return {"decision": "approve", "reason": reason}


def _impacts(work, items):
    """List possible revision sites, without guessing alignments or replacing prose."""
    by_prefix = defaultdict(list)
    for item in items:
        item.update(impact=[], impact_count=0)
        if item["status"] != "rejected":
            for name in [item["entity"], *item["aliases"]]:
                by_prefix[name[:2]].append((name, item))
    if not by_prefix:
        return
    numbers = sorted(
        int(m[1])
        for p in work.glob("*_translated.txt")
        if (m := re.fullmatch(r"(0|[1-9][0-9]{0,8})_translated\.txt", p.name))
        and not p.is_symlink()
        and p.is_file()
        and p.stat().st_size
    )
    for n in numbers:
        path = work / f"{n}_origin.txt"
        if path.is_symlink() or not path.is_file():
            continue
        lines = align.split_paragraphs(text.read_text(path, ""))
        for pos, line in enumerate(lines, 1):
            seen = set()
            for prefix in {line[i : i + 2] for i in range(len(line))} | set(line):
                for name, item in by_prefix.get(prefix, ()):
                    if item["id"] in seen or name not in line:
                        continue
                    if not any(
                        a <= (n, pos) <= b for a, b in map(_bounds, item["rules"])
                    ):
                        continue
                    seen.add(item["id"])
                    item["impact_count"] += 1
                    if len(item["impact"]) < 20:
                        item["impact"].append({"chapter": n, "paragraph": pos})


def book(work):
    with _database(work) as db:
        items = _records(db)
        previous = defaultdict(list)
        if db:
            for key, raw in db.execute(
                "SELECT id,previous FROM revisions ORDER BY rowid DESC"
            ):
                previous[key].append(json.loads(raw))
        version = _version(db)
    approved = defaultdict(list)
    cache = {}
    catalog, unavailable = {}, ""
    if any(i["kind"] == "term" for i in items):
        # A damaged legacy file must not block access to character plans
        # or make an already committed edit appear to have failed.
        try:
            catalog = term_planning.catalog(work, include_conflicts=True)
        except (storage.Conflict, OSError):
            unavailable = "无法核对现有术语库，请修复后再使用审定译名。"
    for item in items:
        if item["kind"] == "term":
            existing = catalog.get(item["entity"], {})
            item["entries"] = existing.get("entries", [])
            item["conflicts"] = existing.get("conflicts", [])
        item["history"] = previous[item["id"]]
        item["stale"] = not _fresh(work, item, cache)
        if (
            item["status"] == "approved"
            and not item["stale"]
            and not _authority(item, catalog)
        ):
            approved[_key(item)].append(item)
    for item in items:
        item["blocked"] = (
            unavailable
            if item["kind"] == "term" and unavailable
            else _conflict(item, approved[_key(item)], catalog)
        )
    _impacts(work, items)
    return {"ok": True, "version": version, "items": items}


def _previous(db, key):
    row = db.execute(
        "SELECT kind,status,content,model,manual,review,updated,signature FROM plans WHERE id=?",
        (key,),
    ).fetchone()
    if not row:
        raise storage.Conflict("这条规划已变化，请重新载入")
    kind, status, raw, model, manual, review, at, signature = row
    snapshot = {
        **json.loads(raw),
        "status": status,
        "at": at,
        "manual": bool(manual),
        "model": model,
        "review": json.loads(review) if review else None,
    }
    db.execute(
        "INSERT INTO revisions VALUES (?,?,?)", (key, signature, _json(snapshot))
    )
    return kind, status, json.loads(raw), model


@storage.locked()
def update(work, body):
    action = body.get("action")
    key = body.get("id")
    if action not in ("save", "approve", "reject", "restore"):
        raise Error("请检查翻译规划操作")
    if key is not None and (
        not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key)
    ):
        raise Error("规划编号无效")
    with _database(work, write=True) as db:
        if body.get("version") != _version(db):
            raise storage.Conflict("规划已变化，请重新载入后核对")
        if key:
            kind, status, record, model = _previous(db, key)
            if body.get("kind", kind) != kind:
                raise Error("不可更改规划类别")
        elif action == "save":
            kind, key, model = body.get("kind"), uuid.uuid4().hex, ""
        else:
            raise Error("请选择规划")
        if action == "save":
            record = validate(work, kind, body.get("item"), manual=True)
            status = "pending"
        elif action == "approve":
            if status != "pending" or not _fresh(work, record, {}):
                raise storage.Conflict("请先核对待审状态和原文依据")
            item = {**record, "kind": kind, "id": key}
            catalog = term_planning.catalog(work) if kind == "term" else {}
            conflict = _conflict(
                item, _approved(work, db, kind, catalog)[_key(item)], catalog
            )
            if conflict:
                raise storage.Conflict(conflict)
            status = "approved"
        elif action == "restore":
            status = "pending"
        else:
            status = "rejected"
        _write(db, key, kind, record, model=model, manual=True, status=status)
        _touch(db)
    return book(work)
