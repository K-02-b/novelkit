"""Candidate edits survive navigation in this tab, without overwriting a newer chapter."""

import os
import shutil
from urllib.parse import quote

from browser_continuity import queue_candidate
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    work = root / "works" / BOOK
    queue_candidate(work, 1, "Revised translation.", "检查修订")
    queue_candidate(work, 2, "First translation.", "检查初译")
    reader = f"{base}/#/work/{quote(BOOK, safe='')}/reader/"
    page.set_default_timeout(6000)
    dialogs = []
    allow = True

    def respond(dialog):
        dialogs.append((dialog.type, dialog.message))
        if allow:
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", respond)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    draft = page.get_by_label("候选译文", exact=True)

    def open_review(initial=True):
        page.locator(".review-banner button").click()
        button("核对初译" if initial else "对比候选稿").click()
        expect(draft).to_be_visible()

    def stored():
        return page.evaluate(
            "Object.keys(sessionStorage).filter(k=>k.includes(':review:')).map(k=>sessionStorage[k])"
        )

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    page.goto(reader + "1")
    button("下一章").first.click()
    open_review()
    edited = "A handwritten first translation."
    draft.fill(edited)
    assert stored() == [edited]
    assert edited not in page.evaluate("JSON.stringify(localStorage)")
    allow = False
    page.go_back()
    expect(page).to_have_url(reader + "2")
    expect(draft).to_have_value(edited)
    assert len(dialogs) == 1 and "尚未采用" in dialogs[0][1]
    allow = True
    page.go_back()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "1")
    open_review(initial=False)
    expect(draft).to_have_value("Revised translation.")
    draft.fill("Manual revision.")
    page.reload()
    assert dialogs[-1][0] == "beforeunload"
    open_review(initial=False)
    expect(draft).to_have_value("Manual revision.")
    button("放弃修改").click()
    expect(draft).to_have_value("Revised translation.")
    assert stored() == [edited]
    draft.fill("Another revision.")
    button("保留原稿").click()
    expect(draft).not_to_be_visible()
    assert stored() == [edited]
    page.goto(reader + "2")
    open_review()
    expect(draft).to_have_value(edited)
    button("采用初译").click()
    expect(draft).not_to_be_visible()
    assert not stored()
    assert (work / "2_translated.txt").read_text() == edited
    print("PASS browser back, reload, independent drafts, discard, dismiss and accept")

    queue_candidate(work, 1, "Second revision.", "检查新版")
    page.goto(reader + "1")
    open_review(initial=False)
    draft.fill("My revision.")
    target = work / "1_translated.txt"
    target.write_text("Concurrent edit.")
    button("采用核对稿").click()
    expect(button("采用核对稿")).to_be_disabled()
    expect(draft).to_have_value("My revision.")
    queue_candidate(work, 1, "New suggestion.", "新候选")
    page.reload()
    open_review(initial=False)
    expect(draft).to_have_value("New suggestion.")
    button("返回校对").click()
    page.locator("summary").filter(has_text="已失效的候选稿修改").click()
    copy = page.get_by_label("失效的候选稿修改", exact=True)
    expect(copy).to_have_value("My revision.")
    expect(copy).not_to_be_editable()
    button("丢弃暂存").click()
    assert not stored()
    assert target.read_text() == "Concurrent edit."
    print(
        "PASS stale edits remain available for copying without replacing the newer text"
    )

    page.evaluate("""() => {
        const original = Storage.prototype.setItem
        Storage.prototype.setItem = function (key, value) {
            if (key.includes(':review:')) throw new DOMException('Quota exceeded')
            original.call(this, key, value)
        }
    }""")
    button("对比候选稿").click()
    draft.fill("Storage unavailable.")
    expect(page.locator("dialog.continuity[open]")).to_contain_text("暂存失败")
    allow = False
    button("返回校对").click()
    assert "离开将丢失修改" in dialogs[-1][1]
    expect(draft).to_have_value("Storage unavailable.")
    assert not model.calls
    print("PASS failed storage warns before leaving and allows cancellation")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
