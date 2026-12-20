#!/usr/bin/env python3
"""Refine：让 AI 逐段点评并修订已有译文，并给出改动理由。

用法：
    python refine.py --dir two --chapter 41                 # 全章
    python refine.py --dir two --chapter 41 --rows 3,7-9    # 只修订选中的行
    python refine.py --dir two --chapter 41 --rows 3 --rag --instruction-file /tmp/instr.txt

与 retranslate.py 的区别
------------------------
* retranslate 是"**重新翻译**"：把中文当输入，产出全新译文。
* refine 是"**评审后修订**"：把"中文 + 现有译文"一起给模型，让它先找问题、
  再给修订稿，并且**必须说明改动理由**；理由会写进 `<章节>_refine.json`，
  面板在对应段落角上显示一个注释图标，悬停即可看到。

上下文 / 提示词 / 术语库 / RAG / 补充要求全部复用 novelkit.prompt，
与整章翻译、局部重译保持同一套注入。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from novelkit import align as nkalign  # noqa: E402
from novelkit import config, llm, storage  # noqa: E402
from novelkit import glossary as nkglossary  # noqa: E402
from novelkit import prompt as nkprompt  # noqa: E402
from novelkit import context as nkcontext, quality, review  # noqa: E402
from novelkit import text as nktext  # noqa: E402
from novelkit import ui  # noqa: E402

GLOBAL_GLOSSARY = config.GLOBAL_GLOSSARY_PATH
DEFAULT_PROMPT = config.DEFAULT_PROMPT_PATH

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_FATAL = 2
EXIT_DEPENDENCY = 3

MAX_SEGMENTS = 40   # 一次修订太多段落容易顾此失彼，超出则分批

# 模型给行号/正文用的键名并不统一，这里都认
_ROW_KEYS = ("row", "index", "id", "no", "seq", "行号", "段号", "paragraph", "line")
_TEXT_KEYS = ("text", "translation", "revised", "revision", "译文", "修订")
_REASON_KEYS = ("reason", "why", "comment", "理由", "说明")


def _pick(item: Dict[str, Any], keys) -> Any:
    for key in keys:
        if key in item and item[key] not in (None, ""):
            return item[key]
    return None


def parse_revision(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """把模型返回的一条修订规范化为 {row, text, reason}；取不到行号则返回 None。"""
    if not isinstance(item, dict):
        return None
    raw_row = _pick(item, _ROW_KEYS)
    try:
        row = int(str(raw_row).strip())
    except (TypeError, ValueError):
        return None
    text = _pick(item, _TEXT_KEYS)
    reason = _pick(item, _REASON_KEYS)
    return {
        "row": row,
        "text": str(text).strip() if isinstance(text, str) else "",
        "reason": str(reason).strip() if isinstance(reason, str) else "",
    }


def parse_rows(spec: str) -> List[int]:
    rows: List[int] = []
    for token in (spec or "").replace("，", ",").split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start, end = (int(x) for x in token.split("-", 1))
            if end < start:
                start, end = end, start
            rows.extend(range(start, end + 1))
        else:
            rows.append(int(token))
    return sorted({r for r in rows if r > 0})


def notes_path(work_dir: Path, chapter: int) -> Path:
    return work_dir / f"{chapter}_refine.json"


def text_hash(text: str) -> str:
    return hashlib.sha1(nktext.normalize_punctuation(text or "").strip().encode("utf-8")).hexdigest()[:16]


def load_notes(work_dir: Path, chapter: int) -> Dict[str, Any]:
    path = notes_path(work_dir, chapter)
    if not path.exists():
        return {"chapter": chapter, "updated": "", "notes": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("notes"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"chapter": chapter, "updated": "", "notes": []}


def merge_notes(existing: Dict[str, Any], new_notes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按行号合并批注：同行的新批注覆盖旧的，其余保留。"""
    by_row: Dict[int, Dict[str, Any]] = {}
    for note in existing.get("notes", []):
        try:
            by_row[int(note.get("row"))] = note
        except (TypeError, ValueError):
            continue
    for note in new_notes:
        by_row[int(note["row"])] = note
    return {
        "chapter": existing.get("chapter"),
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "notes": [by_row[row] for row in sorted(by_row)],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Refine：逐段点评并修订译文，附改动理由",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--expected-version", help=argparse.SUPPRESS)
    parser.add_argument("--dir", required=True, metavar="PATH",
                        help="作品目录（相对路径优先在 works/ 工作区里查找）")
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--rows", default="", metavar="SPEC",
                        help="要修订的行号，如 '3,7-9'（1 基）；留空表示全章")
    parser.add_argument("--profile-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--feedback-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--model", default=config.get_model())
    parser.add_argument("--base_url", default=config.get_base_url())
    parser.add_argument("--api_key", default=None)
    nkcontext.options(parser, partial=True)
    parser.add_argument("--context", type=int, default=500)
    parser.add_argument("--future", type=int, default=0)
    parser.add_argument("--anchor", type=int, choices=[0, 1, 2], default=1)
    parser.add_argument("--temp", type=float, default=0.5)
    parser.add_argument("--top_p", type=float, default=0.8)
    parser.add_argument("--presence_penalty", type=float, default=0.3)
    parser.add_argument("--repetition_penalty", type=float, default=1.1)
    parser.add_argument("--thinking", action="store_true")
    parser.add_argument("--thinking_budget", type=int, default=8192)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-delay", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--instruction", default="", metavar="TEXT")
    parser.add_argument("--instruction-file", default=None, metavar="PATH")
    parser.add_argument("--allow-term-changes", action="store_true")
    parser.add_argument("--ignore-draft", action="store_true",
                        help="不把现有译文交给模型（等价于重新翻译，但仍会给出理由）")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def segment_plan(rows: List[Dict[str, Any]], wanted: List[int]) -> List[Dict[str, Any]]:
    """把选中的对齐行整理成 refine 输入；只保留有原文的行，允许补译缺段。"""
    plan: List[Dict[str, Any]] = []
    for number in wanted:
        row = rows[number - 1]
        zh = "\n".join(row.get("zh_parts") or [])
        en = "\n".join(row.get("en_parts") or [])
        if not zh.strip():
            continue
        plan.append({"row": number, "zh": zh, "en": en, "en_parts": row.get("en_parts") or []})
    return plan


def apply_revisions(en_paras: List[str], rows: List[Dict[str, Any]],
                    plan: List[Dict[str, Any]], revisions: Dict[int, Dict[str, str]], *,
                    original_text: Optional[str] = None):
    """把修订稿回填到英文段落里。返回 (新段落, 批注列表, 替换数)。"""
    replacements = {}
    notes: List[Dict[str, Any]] = []
    changed = 0

    for item in plan:
        number = item["row"]
        revision = revisions.get(number)
        if not revision:
            continue
        raw = revision.get("text") or ""
        # 文件格式是"一段一行、段间空行"，所以模型返回的多行文本必须拆成真正的多段；
        # 否则把带 \n\n 的字符串当成一段写进去，会悄悄改变段落结构、连带打乱对齐。
        paragraphs = [nktext.normalize_punctuation(line).strip()
                      for line in raw.splitlines() if line.strip()]
        if not paragraphs:
            continue
        text = "\n\n".join(paragraphs)
        reason = (revision.get("reason") or "").strip()
        before = item["en"]

        replacements[number] = paragraphs
        if paragraphs != item["en_parts"]:
            changed += 1
        notes.append({
            "row": number,
            "reason": reason or "（模型未给出理由）",
            "before": before,
            "after": text,
            "changed": paragraphs != item["en_parts"],
            "hash": text_hash(text),
        })
    return nkalign.merge_rows(rows, en_paras, replacements, raw=original_text), notes, changed


def main(argv: Optional[List[str]] = None) -> int:
    try:
        return _run(build_parser().parse_args(argv))
    except (storage.Conflict, OSError, ValueError) as exc:
        ui.error(str(exc))
        return EXIT_PARTIAL


def _run(args: argparse.Namespace) -> int:
    work_dir = config.resolve_work_dir(args.dir)
    if not work_dir.is_dir():
        ui.error(f"工作目录不存在: {work_dir}")
        return EXIT_FATAL

    zh_path = work_dir / f"{args.chapter}_origin.txt"
    en_path = work_dir / f"{args.chapter}_translated.txt"
    if not zh_path.exists() or not en_path.exists():
        ui.error(f"需要原文与译文都存在才能 refine：{zh_path.name} / {en_path.name}")
        return EXIT_FATAL

    with storage.locked():
        revision = storage.check_version(work_dir, args.chapter, args.expected_version)
        zh_paras = nkalign.split_paragraphs(zh_path.read_text(encoding="utf-8"))
        raw = en_path.read_bytes().decode("utf-8")
        en_paras = nkalign.split_paragraphs(raw)
    if not zh_paras or not en_paras:
        ui.error("原文或译文为空，无法 refine")
        return EXIT_FATAL

    rows = nkalign.align_paragraphs(zh_paras, en_paras)
    ui.info(f"对齐完成：{len(rows)} 行（中文 {len(zh_paras)} 段 / 英文 {len(en_paras)} 段）")

    if args.rows.strip():
        try:
            wanted = parse_rows(args.rows)
        except ValueError as exc:
            ui.error(f"--rows 解析失败: {exc}")
            return EXIT_FATAL
        invalid = [r for r in wanted if r > len(rows)]
        if invalid:
            ui.error(f"行号超出范围（本章共 {len(rows)} 行）: {invalid}")
            return EXIT_FATAL
    else:
        wanted = list(range(1, len(rows) + 1))

    plan = segment_plan(rows, wanted)
    if not plan:
        ui.error("选中的行没有可修订的内容")
        return EXIT_FATAL

    store = nkglossary.GlossaryStore(str(work_dir), str(GLOBAL_GLOSSARY))
    # 精修不注入本章旧的自动译法，但保留人工指定的译法。
    # 本章 glossary_<N>.json 里的词条多半是上一轮（翻译或精修）自动产出的，
    # 而用户这次的要求很可能正是"这个词应该换个译法"；把它当既定译法注入
    # 会让模型不敢改。作品级 / 全局术语库照常注入（那是人工基准）。
    combined = store.merged_for_request(args.chapter)
    chapter_text = "\n".join(s["zh"] for s in plan)
    future_ctx = nkcontext.adjacent(work_dir, args.chapter, args.future, future=True)
    relevant = store.filter_for_content(combined, chapter_text, future_ctx)
    system_prompt = nkprompt.load_system_prompt(DEFAULT_PROMPT, work_dir)
    prev_ctx = nkcontext.adjacent(work_dir, args.chapter, args.context)
    anchor = nkcontext.anchor(work_dir, args.chapter, args.anchor, prev_ctx)

    instruction = ""
    if args.instruction_file:
        if os.path.exists(args.instruction_file):
            instruction = nktext.read_text(args.instruction_file, "") or ""
            ui.info(f"已载入补充要求（{len(instruction.strip())} 字符）")
        else:
            ui.warn(f"补充要求文件不存在，已忽略: {args.instruction_file}")
    else:
        instruction = args.instruction or ""

    # Both the optional model profile and the task-only note travel on one pipe.
    packet = None
    feedback = ""
    if args.feedback_stdin:
        try:
            packet = json.load(sys.stdin.buffer)
            feedback = nkprompt.refine_feedback(packet["feedback"])
        except (ValueError, KeyError, TypeError):
            raise ValueError("精修意见读取失败，请重新提交") from None

    # 客户端提前创建：RAG 阶段要问一次模型提名关键词；dry-run 不需要
    client = None
    if not args.dry_run:
        options = {}
        try:
            options = llm.translation_options(args, packet=packet)
            client = llm.create_client(**options)
        except llm.DependencyError as exc:
            ui.error(str(exc))
            return EXIT_DEPENDENCY
        except Exception as exc:  # noqa: BLE001
            ui.error(llm.translation_error(exc, options))
            return EXIT_FATAL

    researcher = nkcontext.researcher(work_dir, args) if args.rag else None
    style_inputs = []
    memory_inputs = []
    batches = [plan[i:i + MAX_SEGMENTS] for i in range(0, len(plan), MAX_SEGMENTS)]
    ui.info(f"共 {len(plan)} 段，分 {len(batches)} 批处理")

    all_revisions: Dict[int, Dict[str, str]] = {}
    term_payload: Dict[str, Any] = {}
    failures: List[str] = []

    def request_error(exc, limit=200):
        if not feedback:
            return llm.translation_error(exc, options, limit)
        # Provider errors can echo the request, including fragments of a private note.
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            return f"模型请求失败（HTTP {status}）"
        if isinstance(exc, llm.ResponseParseError):
            return "模型回复未通过精修格式或内容校验"
        return f"精修请求失败（{type(exc).__name__}）"

    for index, batch in enumerate(batches, start=1):
        focus = "\n".join(seg["zh"] for seg in batch)
        chosen, neighbors = nkcontext.partial_context(
            work_dir, args.chapter, focus, args, rows, (s["row"] for s in batch),
            omit_english=args.ignore_draft, term_plans=store.request_plans)
        future = "" if chosen.protected else future_ctx
        active = store.filter_for_content(combined, focus, future)
        style = nkcontext.style(work_dir, args.chapter, focus, args)
        style_inputs.append((focus, style))
        memory_inputs.append((focus, neighbors, chosen))
        research = ""
        if researcher:
            research = nkcontext.research(
                researcher, args, args.chapter, focus, active,
                lambda s, u: llm.ask_terms(client, model=args.model, system=s, user=u), cards=chosen.cards,
                past_only=chosen.protected,
            )
        system, user = nkprompt.build_refine_messages(
            system_prompt, batch, active, anchor=anchor, prev_context=prev_ctx,
            future_context=future, research=research, style=style, book=chosen.block, neighbors=neighbors,
            extra_instruction=instruction, ignore_draft=args.ignore_draft, feedback=feedback)
        if not args.ignore_draft:
            hints = {str(s["row"]): notes for s in batch
                     if (notes := review.inspect(s["zh"], s.get("en"), chosen.cards))}
            if hints:
                system += "\n本地逐行复核提示可能误报，请核实后再修改。\n" + json.dumps(hints, ensure_ascii=False)
        if args.dry_run:
            ui.info(f"[dry-run] 第 {index} 批 {len(batch)} 段；system {len(system)} 字符 / user {len(user)} 字符")
            if not feedback:
                print(user[:2000])
            continue
        params = {
            "model": args.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
            "temperature": args.temp,
            "top_p": args.top_p,
            "presence_penalty": args.presence_penalty,
            "extra_body": {
                "repetition_penalty": args.repetition_penalty,
                "enable_thinking": bool(args.thinking),
                "thinking_budget": args.thinking_budget,
            },
        }

        def attempt():
            response = llm.call_chat(client, retries=0, **params)
            data = llm.extract_json(llm.checked_message(response).content or "")
            if not isinstance(data, dict):
                raise llm.ResponseParseError("返回不是 JSON 对象")
            revisions = data.get("revisions")
            if not isinstance(revisions, list) or not revisions:
                raise llm.ResponseParseError("返回结果缺少 revisions 数组")
            parsed = [parse_revision(item) for item in revisions]
            expected = {seg["row"] for seg in batch}
            if (len(parsed) != len(expected) or not all(parsed)
                    or {r["row"] for r in parsed} != expected):
                raise llm.ResponseParseError("修订行号缺失、重复或与选择不符，拒绝猜测顺序")
            for r in parsed:
                llm.validate_translation(r["text"])
            return llm.coerce_term_payload(data), parsed

        try:
            data, matched = llm.run_with_retry(
                attempt, retries=args.retries, base_delay=args.retry_delay,
                on_retry=lambda n, exc, delay: ui.warn(
                    f"第 {n} 次重试（{delay:.1f}s 后）：{request_error(exc, 120)}"))
        except Exception as exc:  # noqa: BLE001
            error = request_error(exc)
            failures.append(f"第 {index} 批：{error}")
            ui.error(f"第 {index} 批失败：{error}")
            continue

        for r in matched:
            all_revisions[r["row"]] = {"text": r["text"], "reason": r["reason"]}

        for key in ("new_fixed_terms", "new_contextual_terms",
                    "new_aesthetic_sentences", "new_cultural_nuances"):
            value = data.get(key)
            if isinstance(value, dict) and value:
                bucket = term_payload.setdefault(key, {})
                for term, item in value.items():
                    if not term or term not in focus:
                        continue
                    if key == "new_contextual_terms":
                        for context, translation in item.items():
                            bucket.setdefault(term, {}).setdefault(context, translation)
                    else:
                        bucket.setdefault(term, item)

    if args.dry_run:
        return EXIT_OK
    if failures or not all_revisions:
        ui.error("存在失败批次，本次修订未写入")
        for line in failures:
            ui.error(f"  {line}")
        return EXIT_PARTIAL

    new_text, notes, changed = apply_revisions(en_paras, rows, plan, all_revisions, original_text=raw)
    with quality.commit(
        work_dir, args.chapter, revision, new_text, store=store, relevant=relevant,
        source=chapter_text, future=future_ctx, payload=term_payload, args=args,
        alignment=rows,
        checked_rows=((s["row"], s["zh"], all_revisions[s["row"]]["text"]) for s in plan),
        style_inputs=style_inputs, memory_inputs=memory_inputs,
    ):
        ui.ok(f"已写回译文：{len(notes)} 段有批注，其中 {changed} 段实际改动")

        # 批注落盘（按行合并，保留历史批注）
        notes_file = notes_path(work_dir, args.chapter)
        merged = merge_notes(load_notes(work_dir, args.chapter), notes)
        merged["chapter"] = args.chapter
        storage.backup(notes_file)
        nktext.write_json_atomic(str(notes_file), merged)
        ui.info(f"批注已写入 {notes_file.name}（共 {len(merged['notes'])} 条）")

        # 术语入库：与整章翻译同一套规则
        proposed = quality.source_terms(term_payload, chapter_text)
        if any(proposed.values()):
            clean, conflicts = store.sanitize_chapter(
                args.chapter, proposed, allow_changes=args.allow_term_changes)
            if any(clean.values()):
                store.save_chapter(args.chapter, clean, conflicts=conflicts)
            if (work_dir / "global_glossary_tracker.json").exists() or any(clean.values()):
                store.write_tracker()
            store.record_conflicts(conflicts)
            blocked = [c for c in conflicts if c["action"] == "ignored"]
            if blocked:
                ui.warn(f"拦截 {len(blocked)} 条重复术语: "
                        + "、".join(f"{c['term']}→{c['old']}" for c in blocked[:4]))

    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
