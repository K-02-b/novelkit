"""Manage dated cards and approved examples without opening a chapter first."""

import os
import shutil
from urllib.parse import quote

from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.set_default_timeout(6000)
    work = root / "works" / BOOK
    route = base + "/#/work/" + quote(BOOK, safe="") + "/analysis?section=cards"
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    page.goto(route)
    expect(button("只看本章匹配的")).to_have_count(0)
    button("新建记忆卡").click()
    page.get_by_label("中文名称").fill("树叶")
    page.get_by_label("身份与关系").fill("林中精灵")
    expect(page.get_by_label("从第几章生效")).to_have_value("")
    page.get_by_label("从第几章生效").fill("1")
    page.get_by_label("出处章号").fill("0")
    button("关联原文").click()
    page.get_by_label("选取含名称或别名的段落").select_option(index=1)
    fits()
    button("保存记忆卡").click()
    page.get_by_label("搜索本书记忆").fill("精灵")
    button("简介 · 原文第 2 段").click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("树叶")
    button("返回本书记忆").click()
    expect(page.get_by_label("搜索本书记忆")).to_have_value("精灵")
    button("另存版本").click()
    expect(page.get_by_label("从第几章生效")).to_have_value("")
    page.get_by_label("从第几章生效").fill("19")
    button("保存记忆卡").click()
    expect(button("人物与设定 2")).to_be_visible()
    print("PASS book-level anchored versions and return from intro evidence")

    button("已校译例 0").click()
    page.get_by_text("从中英对照添加或更新译例", exact=True).click()
    page.get_by_label("译例章号").fill("1")
    button("读取对照").click()
    page.get_by_label("选择对照行").select_option("2")
    expect(page.locator("details .pair")).to_contain_text("The wind scattered leaves.")
    fits()
    button("存为译例").click()
    button("查看原章").click()
    expect(page.locator(".parallel.reviewing")).to_contain_text(
        "The wind scattered leaves."
    )
    button("返回本书记忆").click()
    expect(button("已校译例 1")).to_have_attribute("aria-pressed", "true")
    (work / "1_translated.txt").write_text("Changed.", encoding="utf-8")
    button("刷新本书记忆").click()
    button("只看失效译例").click()
    button("移除译例").click()
    expect(button("已校译例 0")).to_be_visible()
    assert (work / "1_translated.txt").read_text() == "Changed."
    assert not errors, errors
    assert not model.calls
    print(
        "PASS approved example preview, source row, stale status, removal without editing text"
    )


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        run(browser.new_page(viewport={"width": 320, "height": 840}), *installation)
        browser.close()
