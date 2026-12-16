"""Exercise the library's rename and trash flows in a temporary workspace."""

import os
import re
import shutil
from urllib.parse import quote

from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    shelf = root / "works"
    renamed = "潮声里 #2%"
    other = "第二本"
    trash = shelf / ".trash"
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(8000)
    expect.set_options(timeout=8000)

    def files(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}

    original, untouched = files(shelf / BOOK), files(shelf / other)
    cards = page.locator(".work")
    dialog = page.get_by_role("dialog")

    def card(name):
        return cards.filter(has_text=name)

    def manage(name):
        entry = card(name).get_by_role("button", name="作品管理", exact=True)
        expect(entry).to_be_visible()
        entry.click()
        expect(dialog).to_contain_text(name)
        assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    def choose(name):
        dialog.get_by_role("button", name=name, exact=True).click()

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    page.get_by_role("button", name="进入面板").click()
    expect(cards).to_have_count(2)
    page.goto(base + "/#/work/" + quote(BOOK, safe="") + "/reader/2")
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "2")
    page.goto(base + "/#/overview")
    page.set_viewport_size({"width": 1360, "height": 840})
    old_key = f"novelkit:draft:{quote(BOOK, safe='')}:origin:1"
    new_key = f"novelkit:draft:{quote(renamed, safe='')}:origin:1"
    page.evaluate("key => sessionStorage.setItem(key, 'unsaved')", old_key)
    expect(card(BOOK).locator(".resume")).to_contain_text("第 2 章")
    page.get_by_role("searchbox", name="搜索作品").fill("雾")
    expect(cards).to_have_count(1)
    manage(BOOK)
    choose("重命名作品")
    field = dialog.get_by_label("新作品名")
    field.fill(other)
    choose("保存名称")
    expect(dialog).to_contain_text(re.compile("已(经)?存在|同名"))
    assert files(shelf / BOOK) == original and files(shelf / other) == untouched
    field.fill(renamed)
    choose("保存名称")
    expect(dialog).not_to_be_visible()
    resume = card(renamed).locator(".resume")
    expect(resume).to_contain_text("第 2 章")
    assert page.evaluate("key => sessionStorage.getItem(key)", new_key) == "unsaved"
    assert page.evaluate("key => sessionStorage.getItem(key)", old_key) is None
    assert not (shelf / BOOK).exists() and files(shelf / renamed) == original
    resume.click()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "2")
    expect(page.locator(".passage.zh").first).to_contain_text(BOOK)
    print(
        "PASS filtered rename rejects duplicates, preserves files and resumes chapter 2"
    )

    page.goto(base + "/#/overview")
    expect(cards).to_have_count(2)
    page.set_viewport_size({"width": 320, "height": 840})
    manage(renamed)
    choose("移至回收站")
    expect(dialog).to_contain_text(renamed)
    choose("取消")
    expect(page.get_by_role("button", name="确认移至回收站")).not_to_be_visible()
    assert files(shelf / renamed) == original and not list(trash.glob("*"))
    if not dialog.is_visible():
        manage(renamed)
    choose("移至回收站")
    expect(dialog).to_contain_text(renamed)
    choose("确认移至回收站")
    expect(dialog).not_to_be_visible()
    expect(cards).to_have_count(1)
    expect(cards.locator(".book-title")).to_have_text(other)
    (archived,) = trash.iterdir()
    assert not (shelf / renamed).exists() and files(archived) == original
    assert files(shelf / other) == untouched
    assert not model.calls and not errors, errors
    print("PASS mobile cancellation, recoverable trash and isolation of the other book")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(), *installation)
        finally:
            browser.close()
