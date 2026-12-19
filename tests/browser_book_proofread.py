"""Book and chapter proofreading use the same local report."""

import os
import shutil
from urllib.parse import quote

from browser_continuity import queue_candidate
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    errors = []
    work = root / "works" / BOOK
    for n in range(3, 18):
        (work / f"{n}_origin.txt").write_text("气温降到了零下30度。", encoding="utf-8")
        (work / f"{n}_translated.txt").write_text("It dropped to 30 degrees.")
    queue_candidate(work, 2, "The doors opened.", "检查初译")
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.set_default_timeout(7000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    route = base + "/#/work/" + quote(BOOK, safe="") + "/analysis?section=proofread"
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    page.goto(route)
    button("扫描全书").click()
    expect(page.locator(".result-count")).to_contain_text("已扫描 18 章")
    search = page.get_by_label("筛选全书校对")
    search.fill("正负号")
    button("下一页").click()
    page.locator(".row-result").last.click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("零下30度")
    button("返回全书校对").click()
    expect(search).to_have_value("正负号")
    expect(button("上一页")).to_be_enabled()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    print("PASS scan from the book, page through issues, visit source and return")

    search.fill("初译")
    button("核对 1 份初译").click()
    button("核对初译").click()
    expect(page.get_by_label("候选译文", exact=True)).to_have_value("The doors opened.")
    button("忽略初译").click()
    expect(page.locator("dialog.continuity")).not_to_be_visible()
    page.go_back()
    expect(search).to_have_value("初译")
    expect(page.get_by_text("没有符合条件的提示")).to_be_visible()
    assert not (work / "2_translated.txt").exists()
    assert not model.calls and not errors, errors
    print("PASS local candidate comparison updates the report after returning")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        run(browser.new_page(viewport={"width": 320, "height": 840}), *installation)
        browser.close()
