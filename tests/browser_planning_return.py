"""Verify planning review context after following an evidence or impact link."""

import os
import shutil

from browser_planning import Planner
from browser_planning_review import planning, seed
from browser_webpanel import fixture
from playwright.sync_api import expect, sync_playwright


def inspect(ui, character):
    page = ui.page
    topic = "守卫" if character else "灯塔"
    label = "人物规划" if character else "术语规划"
    section = "回查已译正文" if character else "原文依据"
    source = "第 1 章 · 第 18 段" if character else "第 2 章 · 原文第 18 段"
    if character:
        ui.button("批量审核").click()
    else:
        ui.button(label).click()
    ui.field("规划状态").select_option("")
    ui.field("搜索规划").fill("雾港")
    ui.field("规划每页条数").select_option("10")
    ui.field("审核模式").select_option("full")

    def checkbox(n):
        attr = "所在位置" if character else "固定译名"
        return ui.field(f"选择规划 雾港{topic}{n:02} · {attr}")

    def record(n):
        return page.locator("article.entry").filter(has_text=f"雾港{topic}{n:02} · ")

    if character:
        checkbox(1).check()
    ui.button("下一页").click()
    checkbox(16).check()
    if character:
        checkbox(18).check()
    changed = checkbox(16).input_value()
    record(18).locator("summary").filter(has_text=section).click()
    link = record(18).get_by_role("button", name=source)
    link.evaluate("el => el.scrollIntoView({block:'center'})")
    top = link.bounding_box()["y"]
    link.click()
    expect(page.locator(".parallel.reviewing")).to_contain_text(f"雾港{topic}18")
    back = ui.button("返回翻译规划")
    expect(back).to_be_visible()
    # Another reviewer changes a previously selected plan, restoring the same ID.
    state = planning.book(ui.work)
    for action in ("reject", "restore"):
        state = planning.update(
            ui.work, {"action": action, "version": state["version"], "id": changed}
        )
    if character:
        back.click()
    else:
        page.go_back()
    expect(ui.button(label)).to_have_attribute("aria-pressed", "true")
    expect(ui.field("规划状态")).to_have_value("")
    expect(ui.field("搜索规划")).to_have_value("雾港")
    expect(ui.field("审核模式")).to_have_value("full")
    expect(page.get_by_text("11–20 / 21", exact=True)).to_be_visible()
    expect(checkbox(16)).not_to_be_checked()
    expect(link).to_be_in_viewport()
    assert abs(link.bounding_box()["y"] - top) < 8
    if character:
        expect(checkbox(18)).to_be_checked()
        expect(page.get_by_text("审核范围 · 已勾选 2 条")).to_be_visible()
        assert ui.post(ui.button("估算审核用量"))["estimate"]["total"] == 2
        ui.button("上一页").click()
        expect(checkbox(1)).to_be_checked()
        ui.button("下一页").click()
    else:
        expect(ui.button("估算审核用量")).to_be_disabled()
    print("PASS", label, "restores the source, page, filters and unchanged selections")

    if character:
        ui.button("清空选择").click()
    ui.field("审核模式").select_option("manual")
    ui.field("规划状态").select_option("pending")
    ui.button("下一页").click()
    approve = record(17).get_by_role("button", name="确认使用")
    approve.evaluate("el => el.scrollIntoView({block:'center'})")
    ui.post(approve)
    expect(record(17)).to_have_count(0)
    expect(record(18)).to_be_in_viewport()
    expect(page.get_by_text("11–20 / 20", exact=True)).to_be_visible()
    print("PASS", label, "manual approval keeps the next record in view")


def run(page, root, base, model):
    ui = Planner(page, root, base, model)
    seed(ui.work)
    ui.open()
    inspect(ui, True)
    inspect(ui, False)
    ui.check()
    assert not model.calls


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
