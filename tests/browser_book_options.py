"""Work-wide translation controls share the reader's choices without opening a chapter."""

import os
import shutil
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, TEXT_MODEL, profiles
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    empty = root / "works" / "无章节"
    empty.mkdir()
    (empty / ".novelkit").touch()
    credentials = base + "/api/settings/credentials"
    api = base + "/api/works/" + quote(BOOK, safe="")
    requests, errors = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: requests.append(req.url))
    page.set_default_timeout(8000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def options(book=None):
        parent = page.locator(".work").filter(has_text=book) if book else page
        parent.get_by_role("button", name="作品管理", exact=True).click()
        page.get_by_role("link", name="翻译选项", exact=True).click()
        expect(page.get_by_role("heading", name="翻译选项", exact=True)).to_be_visible()

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(3)
    state, ids = profiles(page, credentials, model)
    options("无章节")
    memory = page.get_by_label("使用本书记忆卡与已校译例")
    memory.uncheck()
    expect(page.get_by_label("补充提示词")).to_be_editable()
    expect(page.get_by_role("alert")).to_have_count(0)
    page.goto(base + "/#/overview")
    options(BOOK)
    expect(memory).to_be_checked()
    memory.uncheck()
    page.get_by_label("检索范围").select_option("past")
    page.get_by_label("模型提名关键词").uncheck()
    expect(page.get_by_label("整章翻译后自动提取剧情记忆")).to_have_count(0)
    for action, name in (("整章翻译模型", TEXT_MODEL), ("精修模型", "default-text")):
        expect(button(action)).to_contain_text("默认")
        button(action).click()
        page.locator(
            f'button[data-profile="{ids["text"]}"][data-model="{name}"]'
        ).click()
        expect(button(action)).to_contain_text(name)
    expect(button("局部重译模型")).to_contain_text("默认")
    for width in (1360, 390, 320):
        page.set_viewport_size({"width": width, "height": 812})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not any("/chapter/" in url for url in requests)
    assert not errors and not model.calls
    print("PASS options work without chapters and keep models and memory per book")

    if page.request.get(api + "/memory/status").json()["semantic"]["ready"]:
        with page.expect_response(api + "/index-book") as response:
            button("建立并启用本地向量索引").click()
        job = response.value.json()["job"]
        assert wait_for_job(page, base, job)["state"] == "done"
        expect(page.get_by_label("用本地向量补查近义段落")).to_be_checked()
        print("PASS index status and semantic retrieval update on completion")

    def fail(intercept):
        intercept.fulfill(status=500, json={"ok": False, "error": "模拟写入失败"})

    page.route("**/snippets", fail)
    prompt = page.get_by_label("补充提示词")
    prompt.fill("保持过去时。")
    back = page.locator(".work-tabs").get_by_role("link", name="中英对照")
    back.click()
    expect(page.get_by_role("alert")).to_contain_text("模拟写入失败")
    expect(prompt).to_have_value("保持过去时。")
    page.unroute("**/snippets", fail)
    back.click()
    expect(page.locator(".chapter-picker")).to_be_visible()
    expect(button("精修模型")).to_contain_text("default-text")
    button("翻译选项").click()
    expect(memory).not_to_be_checked()
    expect(page.get_by_label("检索范围")).to_have_value("past")
    expect(page.get_by_label("模型提名关键词")).not_to_be_checked()
    page.locator(".prompts summary").click()
    button("整章翻译").click()
    expect(prompt).to_have_value("保持过去时。")
    memory.check()
    button("完成").click()
    button("精修模型").click()
    button("默认").click()
    options()
    expect(memory).to_be_checked()
    expect(button("精修模型")).to_contain_text("默认")
    expect(button("整章翻译模型")).to_contain_text(TEXT_MODEL)
    assert page.request.get(credentials).json() == state
    stored = page.evaluate("JSON.stringify([localStorage,sessionStorage])")
    assert not any(key in stored for key in KEYS.values())
    assert not errors and not model.calls
    print("PASS failed prompt save blocks navigation, reader and book share settings")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 812}), *installation)
        finally:
            browser.close()
