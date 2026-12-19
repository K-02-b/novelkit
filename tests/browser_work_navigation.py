"""Check work manager parity and draft protection in a temporary panel."""

import os
import shutil
from urllib.parse import quote

from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    errors, writes, prompts = [], [], []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    dialog = page.get_by_role("dialog")
    tabs = page.get_by_role("navigation", name="作品功能")
    entry = tabs.get_by_role("button", name="作品管理")
    names = (
        "全书逐章分析",
        "翻译规划",
        "审核中心",
        "记忆管理",
        "翻译选项",
        "作品术语库",
        "文风参考",
        "总结与封面",
    )

    def button(name):
        return dialog.get_by_role("button", name=name, exact=True)

    def link(name):
        return dialog.get_by_role("link", name=name, exact=True)

    def menu(trigger):
        trigger.click()
        expect(dialog).to_have_accessible_name("作品管理")
        expect(dialog).to_contain_text(BOOK)
        expect(button("重命名作品")).to_be_enabled()
        expect(button("移至回收站")).to_be_enabled()
        assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        return {name: link(name).get_attribute("href") for name in names}

    def files():
        shelf = root / "works"
        return {
            path.relative_to(shelf): path.read_bytes()
            for path in shelf.rglob("*")
            if path.is_file()
        }

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    page.get_by_role("button", name="进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    destinations = menu(card.get_by_role("button", name="作品管理"))
    assert len(set(destinations.values())) == len(names)
    button("关闭作品管理").click()

    # Chapter 2 is also the shelf's default chapter for style references.
    page.goto(base + "/#/work/" + quote(BOOK, safe="") + "/edit/2?side=origin")
    editor = page.get_by_label("原文正文")
    expect(editor).to_be_editable()
    for width in (1360, 961, 641, 390, 320):
        page.set_viewport_size({"width": width, "height": 720})
        expect(entry).to_be_in_viewport()
        assert tabs.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            width
        )
        assert menu(entry) == destinations
        page.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
    print("PASS shelf and top bar open the same book tools on desktop and mobile")

    def record_write(request):
        if request.method in {"DELETE", "POST"} and "/api/works/" in request.url:
            writes.append(request.url)

    def confirm(prompt):
        prompts.append(prompt.message)
        if leave:
            prompt.accept()
        else:
            prompt.dismiss()

    page.on("request", record_write)
    page.on("dialog", confirm)
    leave = False
    original = files()
    route = page.url
    draft = "灯塔熄灭了。这段文字暂未保存。"
    editor.fill(draft)
    for action in ("重命名作品", "移至回收站", "审核中心"):
        entry.click()
        if action == "审核中心":
            link(action).click()
        else:
            button(action).click()
            if action == "重命名作品":
                dialog.get_by_label("新作品名").fill("改名测试")
                button("保存名称").click()
            else:
                button("确认移至回收站").click()
        expect(dialog).not_to_be_visible()
        assert "未保存的正文" in prompts.pop()
        expect(editor).to_have_value(draft)
        assert page.url == route and not writes and files() == original
    print("PASS declined navigation, rename and trash preserve the draft and all files")

    leave = True
    entry.click()
    link("审核中心").click()
    expect(page.get_by_role("heading", name="审核中心", exact=True)).to_be_visible()
    assert "未保存的正文" in prompts.pop()
    entry.click()
    link("审核中心").click()
    expect(dialog).not_to_be_visible()
    page.go_back()
    page.get_by_role("button", name="恢复草稿").click()
    expect(editor).to_have_value(draft)
    assert not errors and not prompts and not model.calls, errors
    print("PASS accepted navigation, same-page shortcut and editor draft recovery")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(), *installation)
        finally:
            browser.close()
