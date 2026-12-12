"""术语库人工维护：面板里新增/修正一条术语。

三类作用范围（优先级从高到低）：
    work    写入 <作品>/glossary.json —— 这部作品里最高
    global  写入 config/glossary.json —— 所有作品共用（自动流程永不覆盖）
    chapter 写入 glossary_<章号>.json —— 默认，先到先得

术语分四类，值形态不同：
    fixed_terms / aesthetic_sentences / cultural_nuances  扁平 term → 译法或说明
    contextual_terms                                      term → 语境 → 译法
只有固定术语与语境术语要求"键是中文、值是纯英文"；后两类的值是说明文字。

必须守住"先到先得"这条不变量
--------------------------
术语的权威值记在**最早确立它的那一章**的 glossary 文件里，读取时 first-wins。
所以"修改某条术语"不能往当前章再写一遍（那样不生效），而要回写到它的来源章。
本模块按这个规则处理：

  * 术语尚未确立 → 写进指定章（默认取已有 glossary 的最大章号）
  * 已确立且值相同 → 保留原译法，标记人工确认
  * 编辑选中的历史记录 → 校验弹窗原值，只修改选定的来源和语境
  * 已确立但值不同 → 默认**拒绝**并回显旧值，需显式 force 才回写来源章
  * 来源于全局 glossary.json → 章节层不能改它：把作用范围选成
    「全局术语库」即可改（勾选强制覆盖），或直接编辑 config/glossary.json
  * 作用范围 = "global" → 写 config/glossary.json（所有作品共用）

修改作品时同步重建 global_glossary_tracker.json。面板读取时按各层源文件计算生效译法。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from novelkit import glossary as nkglossary  # noqa: E402
from novelkit import text as nktext, storage  # noqa: E402

# 与 novelkit.glossary.CATEGORIES 一致
CATEGORIES = ("fixed_terms", "contextual_terms", "aesthetic_sentences", "cultural_nuances")

# 只有语境术语是"嵌套 dict"（term → context → 译法），其余三类都是扁平 term → 说明
NESTED_CATEGORIES = ("contextual_terms",)
# 这三类的"译法"是说明性文字，允许含中文；固定/语境术语必须纯英文
EXPLANATORY_CATEGORIES = ("aesthetic_sentences", "cultural_nuances")
# 这三类的键必须是中文词条；文化/美学类的键是个说法，可以是任何短串
CJK_KEY_CATEGORIES = ("fixed_terms", "contextual_terms")

CATEGORY_LABELS = {
    "fixed_terms": "固定术语",
    "contextual_terms": "语境术语",
    "aesthetic_sentences": "美学表达",
    "cultural_nuances": "文化虚指",
}


def _lookup_established(store: nkglossary.GlossaryStore, term: str,
                        context: Optional[str]) -> Optional[Dict[str, Any]]:
    """在 fixed_terms / contextual_terms 里找这条术语的权威记录。"""
    for category in CATEGORIES:
        found = store.established(category, term, context)
        if found is None and category in NESTED_CATEGORIES:
            if context is not None:
                continue
            # 语境键未知时，看看该词条有没有任何语境记录
            for key, value in store._estab.items():  # noqa: SLF001 - 需要遍历私有登记表
                if key[0] == "contextual_terms" and key[1] == term:
                    return {"category": category, "chapter": value[0],
                            "value": value[1], "context": key[2]}
            continue
        if found is not None:
            chapter, value = found
            return {"category": category, "chapter": chapter, "value": value,
                    "context": context}
    return None


def _write_entry(data: Dict[str, Dict[str, Any]], term: str, category: str,
                 context: str, translation: str) -> None:
    """把一条术语写进 glossary 数据结构（语境类是嵌套 dict，其余三类是扁平字符串）。"""
    if category in NESTED_CATEGORIES:
        data[category].setdefault(term, {})[context] = translation
    else:
        data[category][term] = translation


def read_global(global_glossary_path: Optional[str], label: str = "") -> Dict[str, Any]:
    """读取全局术语库，按类别整理成面板可直接渲染的结构。"""
    if not global_glossary_path:
        return {"ok": False, "error": "面板没有配置全局术语库路径"}
    raw = nkglossary.load_glossary_file(str(global_glossary_path)) or {}
    entries: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for category in CATEGORIES:
        items = raw.get(category) or {}
        counts[category] = len(items)
        for term, value in items.items():
            entries.append({"term": term, "category": category, "value": value,
                            "scope": "global", "chapter": -1})
    return {
        "ok": True,
        "scope": "global",
        "label": label or "全局术语库",
        "entries": entries,
        "counts": counts,
        "total": sum(counts.values()),
        "categories": [{"id": c, "label": CATEGORY_LABELS[c]} for c in CATEGORIES],
        "path": global_glossary_path,
    }


def add_term(work_dir: Path, global_glossary_path: Optional[str], *,
             term: str, translation: str, category: str = "fixed_terms",
             context: str = "", chapter: Optional[int] = None,
             force: bool = False, scope: str = "chapter",
             update_tracker: bool = True, expected_value: Optional[str] = None) -> Dict[str, Any]:
    """新增/修正一条术语。

    scope:
      "global"  → 写入 config/glossary.json，**所有作品共用**（跨作品基准）。
                  这是唯一由人手工维护、自动流程永不覆盖的一层。
      "work"    → 写入 <作品>/glossary.json，**整本书最高优先级**。
                  适合原著术语、关键设定、人名等"这本书专用"的基准。
      "chapter" → 写入 glossary_<chapter>.json（默认），遵守先到先得。
    """
    term = (term or "").strip()
    translation = (translation or "").strip()
    if category not in CATEGORIES:
        return {"ok": False, "error": "无效术语类别"}
    context = (context or "").strip()

    label = CATEGORY_LABELS.get(category, category)

    if chapter is not None and chapter < 0:
        return {"ok": False, "error": "章节号不可为负数"}
    if not term:
        return {"ok": False, "error": "请填写词条"}
    if not translation:
        return {"ok": False, "error": f"请填写{label}的内容"}
    if category in CJK_KEY_CATEGORIES and not nktext.has_cjk(term):
        return {"ok": False, "error": "术语的词条应是中文（术语库的键是中文原词）"}
    if category not in EXPLANATORY_CATEGORIES and nktext.has_cjk(translation):
        return {"ok": False, "error": "译法必须是纯英文（不能含中文）"}
    if category == "contextual_terms" and not context:
        return {"ok": False, "error": "语境术语必须填写语境说明"}
    # 固定术语的键就是译名，没有"语境"这回事：填了就明确拒绝，
    # 而不是悄悄丢掉（这是以前的 bug）。
    if category == "fixed_terms" and context:
        return {"ok": False,
                "error": "「固定术语」不接受语境说明：它是全篇统一的译名。"
                         "要按语境区分译法，请把类别改成「语境术语」。"}

    if scope not in ("global", "work", "chapter"):
        return {"ok": False, "error": f"未知的作用范围: {scope}"}

    store = nkglossary.GlossaryStore(str(work_dir), global_glossary_path)

    if category != "contextual_terms":
        context = ""
    if scope == "global":
        if not global_glossary_path:
            return {"ok": False, "error": "面板没有配置全局术语库路径"}
        path = Path(global_glossary_path)
        label = "全局术语库"
    elif scope == "work":
        path = Path(store.work_glossary_path)
        label = "作品术语库"
    else:
        if expected_value is not None:
            # 「按章」可能列出旧的重复记录。必须编辑点开的那一条。
            if chapter is None:
                return {"ok": False, "error": "请选择词条所在的章节"}
        else:
            # 新增或确认译法时，回写该类别、原词和语境最早生效的位置。
            existing = store.existing_chapters()
            store.merged_up_to(max(existing, default=0) + 1)
            found = store.established(category, term, context or None)
            if found:
                chapter, value = found
                if chapter < 0:
                    source = "work" if chapter == nkglossary.AUTHORITY_WORK else "global"
                    label = "作品术语库" if source == "work" else "全局术语库"
                    if value == translation:
                        return {"ok": True, "action": "unchanged",
                                "message": f"{label}已有该词条且一致：{term} → {value}"}
                    return {"ok": False, "source": source,
                            "error": f"'{term}' 已在{label}中定为 {value}，请到对应范围修改"}
            if chapter is None:
                chapter = max(existing, default=1)
        path = work_dir / f"glossary_{chapter}.json"
        label = f"第 {chapter} 章"

    data = nkglossary.read_for_update(path)
    previous = _entry_value(data, category, term, context, expected_value)
    same = previous == translation
    if previous is not None and not same and not force:
        return {"ok": False, "conflict": True, "old_value": previous,
                "origin_chapter": chapter, "source": scope,
                "error": f"{label}已有 '{term}' = “{previous}”，请核对后勾选「允许覆盖已有译法」"}

    keys = nkglossary.manual_keys(path) if scope == "chapter" else set()
    key = (category, term, context or None)
    if not same or (scope == "chapter" and key not in keys):
        _write_entry(data, term, category, context, translation)
        path.parent.mkdir(parents=True, exist_ok=True)
        if scope == "chapter":
            nkglossary.write_chapter_file(path, data, keys | {key})
        else:
            storage.backup(path)
            nktext.write_json_atomic(str(path), data)
        if update_tracker:
            store.reset()
            store.write_tracker()

    result = {
        "ok": True,
        "action": "unchanged" if same else "added" if previous is None else "overridden",
        "message": f"{label}已确认：{term} → {translation}",
        "scope": scope, "file": path.name, "category": category, "context": context or None,
    }
    if scope == "chapter":
        result.update(chapter=chapter, tracker="global_glossary_tracker.json")
    elif scope == "global":
        result["global_path"] = str(path)
    return result


def _entry_value(data: Dict, category: str, term: str, context: str, expected: Optional[str]):
    value = data.get(category, {}).get(term)
    if category == "contextual_terms" and value is not None:
        if not isinstance(value, dict):
            raise storage.Conflict("语境术语格式有误，请先检查来源文件")
        value = value.get(context)
    if expected is not None and value != expected:
        raise storage.Conflict("该词条已被修改或删除，请刷新术语库后重试")
    return value


def delete_term(work_dir: Path, global_glossary_path: Optional[str], *,
                term: str, context: str = "", scope: str = "chapter",
                category: str = "", chapter: Optional[int] = None,
                expected_value: Optional[str] = None) -> Dict[str, Any]:
    """Only remove the explicitly requested scope and sense."""
    term = (term or "").strip()
    store = nkglossary.GlossaryStore(str(work_dir), global_glossary_path)
    if scope == "work":
        path = Path(store.work_glossary_path)
        chapter = nkglossary.AUTHORITY_WORK
    elif scope == "global" and global_glossary_path:
        path = Path(global_glossary_path)
        chapter = nkglossary.AUTHORITY_GLOBAL
    elif scope == "chapter" and chapter is not None:
        if type(chapter) is not int or chapter < 0:
            return {"ok": False, "error": "章节号无效"}
        path = work_dir / f"glossary_{chapter}.json"
    elif scope == "chapter":
        existing = store.existing_chapters()
        store.merged_up_to(max(existing, default=0) + 1)
        if category:
            hit = store.established(category, term, context or None)
            chapter = hit[0] if hit else None
        else:
            found = _lookup_established(store, term, context or None)
            chapter = found["chapter"] if found else None
        if chapter is None or chapter < 0:
            return {"ok": False, "error": "章节层没有这条记录，请核对作用范围和语境"}
        path = work_dir / f"glossary_{chapter}.json"
    else:
        return {"ok": False, "error": "无效作用范围"}
    data = nkglossary.read_for_update(path)
    if not category:
        category = next((cat for cat in CATEGORIES if term in data.get(cat, {})), "")
    if category not in CATEGORIES:
        return {"ok": False, "error": "找不到指定类别的词条"}
    _entry_value(data, category, term, context, expected_value)
    bucket = data.get(category, {})
    if term not in bucket or (context and category != "contextual_terms"):
        return {"ok": False, "error": "找不到指定词条"}
    if category == "contextual_terms":
        if not context or context not in bucket[term]:
            return {"ok": False, "error": "请选择确切的语境"}
        del bucket[term][context]
        if not bucket[term]:
            del bucket[term]
    else:
        del bucket[term]
    if chapter >= 0:
        keys = nkglossary.manual_keys(path)
        keys.discard((category, term, context or None))
        nkglossary.write_chapter_file(path, data, keys)
    else:
        storage.backup(path)
        nktext.write_json_atomic(str(path), data)
    store.reset()
    if scope != "global":
        store.write_tracker()
    return {"ok": True, "action": "deleted", "message": f"已删除 {term}", "chapter": chapter}


def search(work_dir: Path, global_glossary_path: Optional[str], term: str) -> Dict[str, Any]:
    """查询一条术语的权威记录（供模态框在提交前提示冲突）。"""
    term = (term or "").strip()
    if not term:
        return {"ok": True, "found": False}
    store = nkglossary.GlossaryStore(str(work_dir), global_glossary_path)
    existing = store.existing_chapters()
    if existing:
        store.merged_up_to(max(existing) + 1)
    found = _lookup_established(store, term, None)
    for cat in CATEGORIES:
        value = (store.work_glossary.get(cat) or {}).get(term)
        if value is not None:
            shown = value if isinstance(value, str) else " / ".join(str(v) for v in value.values())
            return {"ok": True, "found": True, "source": "work",
                    "category": cat, "value": shown, "scope": "work"}
    for cat in CATEGORIES:
        value = (store.global_glossary.get(cat) or {}).get(term)
        if value is not None:
            shown = value if isinstance(value, str) else " / ".join(str(v) for v in value.values())
            return {"ok": True, "found": True, "source": "global",
                    "category": cat, "value": shown}
    if found is None:
        return {"ok": True, "found": False}
    return {"ok": True, "found": True, "source": "chapter",
            "category": found["category"], "chapter": found["chapter"],
            "value": found["value"], "context": found.get("context")}
