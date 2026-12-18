"""Exercise both planning review queues in a private temporary panel."""

import json
import os
import re
import shutil
import sys

from browser_planning import Planner
from browser_webpanel import ROOT, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import planning

LOCKED = "雾港灯塔21"


def seed(work):
    """Pre-existing proposals, including manual decisions and a protected term."""
    for chapter, kind, subject in ((1, "character", "守卫"), (2, "term", "灯塔")):
        names = [f"雾港{subject}{n:02}" for n in range(1, 22)]
        names += [f"{place}{subject}" for place in ("北岸", "东海", "西岬")]
        lines = [f"{name}位于港口。" for name in names]
        (work / f"{chapter}_origin.txt").write_text("\n".join(lines), encoding="utf-8")
        plans = []
        for pos, (name, line) in enumerate(zip(names, lines), 1):
            rule = {"start": chapter, "instruction": "保留编号。"}
            if kind == "term":
                rule["translation"] = f"Lighthouse {pos}"
            plans.append(
                {
                    "entity": name,
                    "attribute": "所在位置",
                    "truth": "位于港口。",
                    "rules": [rule],
                    "evidence": [{"chapter": chapter, "paragraph": pos, "quote": line}],
                }
            )
        planning.publish(work, kind=kind, model="legacy", plans=plans, completed={})
        book = planning.book(work)
        for item, action in zip(book["items"][-2:], ("approve", "reject")):
            book = planning.update(
                work, {"version": book["version"], "action": action, "id": item["id"]}
            )
    (work / "glossary.json").write_text(
        json.dumps({"fixed_terms": {LOCKED: "Beacon Tower"}}), encoding="utf-8"
    )


def manual(ui):
    page = ui.page
    opening = page.locator("summary").filter(has_text="批量审核")
    selected = page.get_by_role("checkbox", name=re.compile(r"^选择规划 "))
    reviewed = {r["id"]: r for r in ui.records() if r["status"] != "pending"}
    assert len(reviewed) == 4

    opening.click()
    expect(selected).to_have_count(20)
    ui.field("全选当前页").check()
    expect(selected.first).to_be_checked()
    ui.button("下一页").click()
    expect(selected).to_have_count(2)
    expect(selected.first).not_to_be_checked()
    ui.button("全选全部待审").click()
    expect(selected.last).to_be_checked()
    selected.last.uncheck()
    expect(ui.field("全选当前页")).not_to_be_checked()
    ui.layout("planning-batch")
    ui.field("搜索规划").fill("雾港")
    expect(ui.button("批量确认")).not_to_be_visible()
    ui.button("全选匹配待审").click()
    result = ui.post(ui.button("批量确认"))
    assert result["batch"]["changed"] == 21 and not result["batch"]["skipped"]
    assert "21" in ui.confirmations[-1]
    ui.field("搜索规划").clear()
    expect(selected).to_have_count(1)
    selected.first.check()
    assert ui.post(ui.button("批量忽略"))["batch"]["changed"] == 1
    expect(selected).to_have_count(0)
    assert all(
        r["status"] == "pending"
        for r in ui.records()
        if r["entity"].startswith("雾港灯塔")
    )
    print(
        "PASS page, search and individual choices affect only selected pending character plans"
    )

    ui.button("术语审定").click()
    opening.click()
    ui.button("全选全部待审").click()
    result = ui.post(ui.button("批量确认"))
    assert "22" in ui.confirmations[-1]
    assert result["batch"]["changed"] == 21
    (skipped,) = result["batch"]["skipped"]
    assert "Beacon Tower" in skipped["reason"]
    expect(page.get_by_text("跳过 1 条", exact=False).first).to_be_visible()
    page.reload()
    rows = ui.records()
    assert {r["id"]: r for r in rows if r["id"] in reviewed} == reviewed
    assert next(r for r in rows if r["entity"] == "北岸守卫")["status"] == "rejected"
    (pending,) = [r for r in rows if r["status"] == "pending"]
    assert pending["entity"] == LOCKED and pending["id"] == skipped["id"]
    assert not ui.model.calls
    print(
        "PASS cross-page term approval skips manual locks and preserves previous decisions"
    )


def run(page, root, base, model):
    ui = Planner(page, root, base, model)
    seed(ui.work)
    ui.open()
    manual(ui)
    ui.check()


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
