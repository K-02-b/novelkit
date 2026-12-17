"""Shared context planning for whole chapters, partial edits and review."""

from __future__ import annotations

import html
import json
from copy import copy
from pathlib import Path

from . import memory, planned_context, rag, styles, text, ui


def anchor(work: Path, target: int, strength: int, previous: str = "") -> str:
    parts = []
    if strength and target > 0:
        intro = text.read_text(str(work / "0_translated.txt"), "").strip()
        if intro:
            parts.append(
                f"<work_introduction>\n{html.escape(intro[:2400], quote=False)}\n</work_introduction>"
            )
    if strength == 2 and target > 1:
        first = text.read_text(str(work / "1_translated.txt"), "")
        sample = " ".join(first.split()[:500])[:3600]
        if sample and sample not in " ".join(previous.split()):
            parts.append(
                f"<first_chapter_sample>\n{html.escape(sample, quote=False)}\n</first_chapter_sample>"
            )
    return "\n".join(parts)


def adjacent(work: Path, target: int, amount: int, *, future=False, unit="auto") -> str:
    """Read the nearest available chapters in story order, even for sparse numbering."""
    if not amount:
        return ""
    if unit == "auto":
        unit = "chars" if future else "words"
    suffix = "_origin.txt" if future else "_translated.txt"
    numbers = text.chapter_files(str(work), suffix)
    ids = (
        (n for n in numbers if n > target)
        if future
        else (n for n in reversed(numbers) if 0 < n < target)
    )
    remaining, parts = abs(amount), []
    for n in ids:
        raw = text.read_text(str(work / f"{n}{suffix}"), "").strip()
        if not raw:
            continue
        if amount > 0:
            clipped = (text.take_head if future else text.take_tail)(raw, remaining, unit)
            remaining -= text.count_units(raw, unit)
        else:
            clipped = raw
            remaining -= 1
        parts.append(clipped)
        if remaining <= 0:
            break
    return "\n\n".join(parts if future else reversed(parts))


def neighbors(rows, selected, *, distance=2, omit_english=False, limit=2400, past_only=False) -> str:
    """Nearby aligned dialogue is evidence only. Never mark these rows as targets."""
    focus = set(selected)
    nearby = set()
    for offset in range(1, min(5, distance) + 1):
        for number in sorted(focus):
            for other in (number - offset, number + offset):
                if past_only and other >= min(focus):
                    continue
                if 0 < other <= len(rows) and other not in focus:
                    nearby.add(other)
                    if len(nearby) >= 12:
                        break
            if len(nearby) >= 12:
                break
        if len(nearby) >= 12:
            break
    if not nearby:
        return ""
    width = max(24, min(320, (limit // len(nearby) - 32) // (1 if omit_english else 2)))
    examples = []
    for n in sorted(nearby):
        row = rows[n - 1]
        item = {"row": n, "zh": (row["zh"] or "")[:width]}
        if not omit_english:
            item["en"] = (row["en"] or "")[:width]
        line = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        if len(line) + 1 <= limit:
            examples.append(line)
            limit -= len(line) + 1
    return "\n".join(examples)


def partial_context(
    work, number, source, args, rows, selected, *, omit_english=False, term_plans=None
):
    """Use original paragraph coordinates even for gapped, merged or sparse rows."""
    selected = tuple(selected)
    positions = planned_context.positions(rows, selected)
    distance = getattr(args, "neighbors", 2)
    nearby = neighbors(rows, selected, distance=distance, omit_english=omit_english)
    chosen = continuity(
        work, number, source, args, nearby, positions=positions, term_plans=term_plans
    )
    if chosen.protected and nearby:
        # A paragraph after the selection may contain the reveal itself.
        earlier = neighbors(
            rows, selected, distance=distance, omit_english=omit_english, past_only=True
        )
        if earlier != nearby:
            nearby = earlier
            chosen = memory.select(
                work,
                number,
                source,
                nearby,
                positions=positions,
                term_plans=term_plans,
                enabled=not getattr(args, "no_memory", False),
            )
    return chosen, nearby


def continuity(work, number, source, args, nearby="", *, positions=None, term_plans=None):
    chosen = memory.select(
        work, number, source, nearby, positions=positions, term_plans=term_plans,
        enabled=not getattr(args, "no_memory", False),
    )
    if chosen.protected:
        ui.info("翻译规划保护揭露顺序，本次不引用后文")
    if chosen.omitted_rules:
        ui.warn(
            f"记忆额度不足，有 {chosen.omitted_rules} 条翻译指令未纳入，建议分段处理"
        )
    if chosen.planning:
        ui.info(f"翻译规划 · {len(chosen.planning)} 条适用指令")
    if chosen.tone_conflict:
        ui.info("相同台词的语气线索有差异，本次跳过冲突译例")
    if chosen.block:
        ui.info(f"本书记忆 · {len(chosen.cards)} 条人物与设定 · {len(chosen.facts)} 条剧情与偏好 · {len(chosen.examples)} 条已校译例")
    return chosen


def style(work, number, source, args):
    if args.no_style:
        return ""
    selected = styles.select(work, number, source)
    for warning in selected.warnings:
        ui.warn(warning)
    if selected.matches:
        ui.info(
            "文风参考 · "
            + selected.scene
            + " · "
            + "、".join(f"{m['title']} / {m['chapter']}（{m['reason']}）" for m in selected.matches)
        )
    return selected.block


def options(parser, *, partial=False):
    parser.add_argument("--no-memory", action="store_true", help="本次不使用已确认的作品记忆和译例")
    parser.add_argument("--no-style", action="store_true", help="本次禁用作品的文风参考库")
    if partial:
        parser.add_argument(
            "--neighbors",
            type=int,
            choices=range(6),
            default=2,
            help="同章只读邻段数（两侧各 0~5 段）",
        )
    parser.add_argument("--rag", action="store_true", help="检索本书其他章节的术语用法")
    parser.add_argument(
        "--rag-scope",
        choices=["past", "future", "all"],
        default="all",
        help="past 只查前文，future 只查后文，all 从前后文择优（默认）",
    )
    parser.add_argument("--semantic", action="store_true", help="与 --rag 一起使用，补充本地向量索引中的相近段落")
    parser.add_argument("--rag-terms", type=int, default=10, help="最多检索的术语数")
    parser.add_argument("--rag-snippets", type=int, default=3, help="每个术语最多取几条片段")
    parser.add_argument("--rag-window", type=int, default=100, help="匹配处两侧的字符数")
    parser.add_argument("--rag-budget", type=int, default=9000, help="检索块最大字符数")
    parser.add_argument(
        "--no-rag-ask",
        dest="rag_ask",
        action="store_false",
        help="关闭候选词模型提名，仅使用词表和本地发现",
    )


def researcher(work, args):
    return rag.TermResearcher(
        str(work),
        scope=args.rag_scope,
        window=max(0, args.rag_window),
        snippets_per_term=max(0, args.rag_snippets),
        max_terms=args.rag_terms,
        budget=args.rag_budget,
        semantic=getattr(args, "semantic", False),
    )


def research(engine, args, chapter, source, relevant, complete=None, *, cards=(), past_only=False):
    if args.rag_budget <= 0 or args.rag_terms <= 0:
        return ""
    if past_only and engine.scope != "past":
        if engine.scope == "future":
            return ""
        # The engine is shared across chapters. Restrict before retrieval,
        # including semantic matches and candidate discovery, never afterwards.
        engine = copy(engine)
        engine.scope = "past"
    proposals = []
    if args.rag_ask and not args.dry_run and complete is not None:
        try:
            proposals = engine.propose_terms(source, relevant, complete=complete)
            if proposals:
                ui.info("RAG 模型提名关键词: " + "、".join(proposals))
        except Exception as exc:  # noqa: BLE001 - the optional provider can fail independently
            ui.warn(f"RAG 模型提名失败，改用本地候选（{type(exc).__name__}）")
    try:
        found = engine.research(source, relevant, current_chapter=chapter, extra_terms=proposals, cards=cards)
        block = engine.render(found)
        for message in getattr(engine, "warnings", ()):
            ui.warn(message)
        if block:
            ui.info(
                f"RAG 检索 · {block.count('<term ')} 词 · "
                f"{block.count('<past ')} 条前文 · {block.count('<future ')} 条后文"
            )
        return block
    except (OSError, ValueError, UnicodeError) as exc:
        ui.warn(f"RAG 读取失败，已跳过（{type(exc).__name__}）")
        return ""
