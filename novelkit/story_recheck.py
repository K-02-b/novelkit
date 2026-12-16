"""Targeted, opt-in rechecks. One request per evidence window, no nested calls."""

from __future__ import annotations

import json
from itertools import islice

from . import align, llm, observer, storage, story, story_tools
from . import story_dependencies as deps

_GROUP = 8
_INSTRUCTIONS = """
本次任务是增量复核。JSON 中 chapter 是需要检查的章节，passages 是本章原文片段（键为原段号）。
previous 是本次变化后仍可查阅的前文证据，pending 只能作线索。旧证据可能已撤回，不能推断缺失内容。
existing 是本章已有记录，不能修改或重复提取。只提出受前文变化影响、原文明确支持的遗漏或修正。
不得把后来才知道的事写回前文。不要查询工具，仅返回 facts。没有必要补充时返回 {"facts":[]}。"""


def estimate(task, budget):
    """Bind the optional spend to the same source and profile as extraction."""
    if type(budget) is not int or not 0 <= budget <= 100:
        raise observer.Error("增量复核请求上限应为 1 至 100 的整数，0 表示关闭")
    with story._database(task.work) as db:
        waiting = {
            n: tokens
            for n, tokens in deps.pending(db).items()
            if n in task.digests and n not in task.pending
        }
    plan = task.estimate
    plan["recheck"] = {
        "pending": len(waiting),
        "chapters": sorted(waiting)[:10],
        "model": plan["model"],
        "budget": budget,
        "max_calls": budget,
    }
    if budget:
        plan["version"] = story._digest(
            json.dumps(
                [plan["version"], budget, waiting, _INSTRUCTIONS], sort_keys=True
            )
        )


def _window(source, previous, existing):
    """Prioritize matching details and existing citations, then local neighbors."""
    lines = align.split_paragraphs(source)
    points = {row["paragraph"]: 3 for row in existing}
    names = {r["subject"] for r in previous}
    for pos, line in enumerate(lines, 1):
        if any(deps.related(r, line) for r in previous):
            points[pos] = 4
        elif any(name in line for name in names):
            points.setdefault(pos, 2)
    for pos in list(points):
        for near in (pos - 1, pos + 1):
            if 1 <= near <= len(lines):
                points.setdefault(near, 1)
    # A removed or renamed hint may no longer have a visible name or citation.
    # Use only this chapter's text in that case, never a withdrawn quotation.
    if not points:
        return next(observer.chunks(source), {})
    remaining = observer.MAX_CHARS
    chosen = {}
    for pos in sorted(points, key=lambda n: (-points[n], n)):
        line = lines[pos - 1]
        if len(line) > remaining:
            if chosen:
                continue
            anchor = next((name for name in sorted(names) if name in line), "")
            start = max(0, line.find(anchor) - remaining // 3)
            line = line[start : start + remaining]
        chosen[pos] = line
        remaining -= len(line)
        if not remaining or len(chosen) >= observer.MAX_ROWS:
            break
    return dict(sorted(chosen.items()))


def _context(task, chapter, tokens):
    """Build the exact scope again at publication time to detect races."""
    work = task.work
    source = observer._check_source(task, chapter)
    index = story_tools.Index(work, chapter)
    with story._database(work) as db:
        queued = deps.pending(db).get(chapter, {})
        if any(queued.get(k) != v for k, v in tokens.items()):
            return None
        rows = db.execute(
            """SELECT id FROM facts WHERE status IN ('approved','pending')
               AND revealed<=? AND json_extract(payload,'$.chapter')=?""",
            (chapter, chapter),
        )
        local = deps.items(db, [row[0] for row in rows])
    previous = [
        row
        for row in index.rows
        if row["id"] in tokens
        and (row["until"] is None or row["until"] >= chapter)
        and story._fresh(work, row, index.cache)
    ]
    session = story_tools.Session(index)
    evidence = json.loads(
        session._pack(previous, "get_evidence", story_tools.MAX_CHARS)
    )
    # An unusually long group of citations may not fit in the shared memory
    # window. Leave the unsent changes in the queue for a later request.
    withheld = {r["id"] for r in previous} - session.shown.keys()
    previous = list(session.shown.values())
    names = {r["subject"] for r in previous}
    existing = [
        r
        for r in local.values()
        if story_tools._eligible(r, chapter, index.viewpoint)
        and (not names or names.intersection((r["subject"], r["object"])))
        and story._fresh(work, r, index.cache)
    ][: observer.MAX_FACTS]
    passages = _window(source, previous, existing)
    data = {
        "chapter": chapter,
        "passages": passages,
        "previous": evidence,
        "viewpoint_limited": any(r["known_by"] for r in previous + existing),
        "existing": [
            {
                k: r[k]
                for k in (
                    "subject",
                    "object",
                    "kind",
                    "topic",
                    "value",
                    "paragraph",
                    "status",
                )
            }
            for r in existing
        ],
    }
    return data, session, {k: v for k, v in tokens.items() if k not in withheld}


def _propose(task, client, data, session):
    # Skip automatic retries and tool/JSON negotiation. Every provider call
    # consumes exactly one unit of the separately confirmed budget.
    try:
        response = llm.call_chat(
            client,
            model=task.estimate["model"],
            retries=0,
            messages=[
                {"role": "system", "content": observer._SYSTEM + _INSTRUCTIONS},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
        )
        calls, obj = story_tools._answer(response)
        if calls:
            raise observer.Error("复核不支持追加查询")
        drafts = observer._drafts(obj, data["chapter"], data["passages"], session)
    except Exception:  # noqa: BLE001 - provider errors may include credentials
        raise observer.Error(
            f"第 {data['chapter']} 章增量复核未完成，已保留进度，请重新估算"
        ) from None
    if data["viewpoint_limited"]:
        for draft in drafts:
            draft["known_by"] = [session.index.viewpoint]
    return drafts


def _publish(task, chapter, tokens, data, session, drafts):
    def complete(db, keys):
        deps.record_reads(db, chapter, session.shown, work=task.work)
        deps.finish(db, chapter, tokens)
        if keys:
            db.execute(
                "CREATE TABLE IF NOT EXISTS recheck_drafts(fact_id TEXT PRIMARY KEY)"
            )
            db.executemany(
                "INSERT INTO recheck_drafts VALUES (?)", ((k,) for k in keys)
            )

    with storage.locked():
        updated = _context(task, chapter, tokens)
        if (
            not updated
            or updated[0] != data
            or updated[1].index.viewpoint != session.index.viewpoint
        ):
            print(f"第 {chapter} 章依据已变动，保留到下次复核")
            return None
        return story.add_drafts(task.work, drafts, on_insert=complete)


def run(task, client):
    budget = task.estimate["recheck"]["budget"]
    attempted = set()
    added = 0
    for attempt in range(1, budget + 1):
        with storage.locked():
            with story._database(task.work) as db:
                waiting = deps.pending(db)
            next_chapter = next(
                (n for n in waiting if n in task.digests and n not in attempted), None
            )
            if next_chapter is None:
                break
            chapter = next_chapter
            tokens = dict(islice(waiting[chapter].items(), _GROUP))
            prepared = _context(task, chapter, tokens)
            if not prepared:
                attempted.add(chapter)
                continue
            data, session, tokens = prepared
        print(
            f"增量复核第 {chapter} 章（{attempt}/{budget}），核对 {len(tokens)} 条变动",
            flush=True,
        )
        drafts = _propose(task, client, data, session)

        saved = _publish(task, chapter, tokens, data, session, drafts)
        if saved is None:
            attempted.add(chapter)
        else:
            added += saved

    with story._database(task.work) as db:
        left = len(deps.pending(db).keys() & task.digests.keys())
    print(f"增量复核完成，新增 {added} 条待审草稿，所选范围剩余 {left} 章待复核")
    return added
