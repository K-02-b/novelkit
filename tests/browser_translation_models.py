"""Exercise reader model overrides, remembered choices and live defaults on loopback."""

import os
import shutil
from urllib.parse import quote

from browser_cover import KEYS, TEXT_MODEL, profiles
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    (root / "works" / BOOK / "2_origin.txt").write_text("门开了。", encoding="utf-8")
    credentials = base + "/api/settings/credentials"
    api = base + "/api/works/" + quote(BOOK, safe="")
    errors = []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def reader(chapter, book=BOOK):
        page.goto(f"{base}/#/work/{quote(book, safe='')}/reader/{chapter}")
        expect(page.locator(".chapter-picker")).to_have_attribute(
            "data-chapter", str(chapter)
        )

    def choose(trigger, name, tab=page):
        tab.get_by_role("button", name=trigger, exact=True).click()
        expect(tab.get_by_role("button", name="默认", exact=True)).to_be_visible()
        tab.locator(
            f'button[data-profile="{ids["text"]}"][data-model="{name}"]'
        ).click()
        expect(button(trigger)).to_contain_text(name)

    def submit(action, label, text, expected):
        calls = len(model.calls)
        start = {"translate": "开始翻译", "retranslate": "开始重译", "refine": "开始精修"}
        with page.expect_response(api + "/" + action) as response:
            button(label).click()
            expect(page.get_by_role("dialog")).to_contain_text(expected or "translator")
            assert len(model.calls) == calls
            button(start[action]).click()
        result = response.value
        assert result.ok, result.text()
        body = result.request.post_data_json
        assert "feedback" not in body
        assert body["no_memory"] is True
        assert body["profile_version"] == state["version"]
        if expected:
            assert body["profile_id"] == ids["text"] and body["model"] == expected
        else:
            assert "profile_id" not in body and "model" not in body
        expect(page.locator(".en p").first).to_have_text(text, timeout=16000)
        assert [r["model"] for r in model.calls[calls:]] == [expected or "translator"]

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    state, ids = profiles(page, credentials, model)
    reader(2)
    expect(button("整章翻译模型")).to_contain_text("默认")
    other = page.context.new_page()
    other.goto(page.url)
    other.get_by_role("button", name="翻译选项").click()
    other.get_by_label("使用本书记忆卡与已校译例").uncheck()
    other.get_by_role("button", name="完成", exact=True).click()
    choose("整章翻译模型", TEXT_MODEL, other)
    other.close()
    button("翻译选项").click()
    expect(page.get_by_label("使用本书记忆卡与已校译例")).not_to_be_checked()
    page.get_by_label("跨章检索 RAG").uncheck()
    button("完成").click()
    model.result = {"translated_content": "The door opened."}
    submit("translate", "翻译本章", "The door opened.", TEXT_MODEL)
    reader(2, "第二本")
    expect(button("整章翻译模型")).to_contain_text("默认")
    reader(2)
    page.reload()
    button("更多操作").click()
    expect(button("整章翻译模型")).to_contain_text(TEXT_MODEL)
    button("关闭更多操作").click()
    print("PASS cross-tab model and memory updates, per-book recall and retranslation")

    reader(1)
    expect(button("精修模型")).to_contain_text("默认")
    choose("精修模型", "default-text")
    button("选择段落").click()
    page.get_by_label("选择第 1 行", exact=True).check()
    expect(button("精修模型")).to_contain_text("default-text")
    expect(button("局部重译模型")).to_contain_text("默认")
    choose("局部重译模型", TEXT_MODEL)
    for width in (390, 320):
        page.set_viewport_size({"width": width, "height": 812})
        for label in ("局部重译模型", "精修模型", "局部重译", "精修选中 1 段"):
            expect(button(label)).to_be_in_viewport(ratio=0.98)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    model.result = {"translations": [{"row": 1, "text": "It swung open."}]}
    submit("retranslate", "局部重译", "It swung open.", TEXT_MODEL)
    page.reload()
    button("选择段落").click()
    page.get_by_label("选择第 1 行", exact=True).check()
    expect(button("局部重译模型")).to_contain_text(TEXT_MODEL)
    expect(button("精修模型")).to_contain_text("default-text")
    assert page.request.get(credentials).json() == state
    stored = page.evaluate("JSON.stringify([localStorage, sessionStorage])")
    assert all(key not in stored for key in KEYS.values())
    print(
        "PASS mobile selection dock, independent choices, unchanged global configuration"
    )

    def change(action, group, **params):
        result = page.request.post(
            credentials,
            data={
                "action": action,
                "id": ids[group],
                "version": state["version"],
                **params,
            },
        )
        assert result.ok, result.text()
        return result.json()["status"]

    state = change("delete_profile", "text")
    button("精修选中 1 段").click()
    expect(page.locator("dialog[open] [role=alert]")).to_contain_text("配置组已移除")
    button("默认").click()
    assert len(model.calls) == 2
    page.reload()
    expect(button("精修模型")).to_contain_text("默认")
    state = change("activate_profile", "global", model="translator")
    button("选择段落").click()
    page.get_by_label("选择第 1 行", exact=True).check()
    model.result = {
        "revisions": [{"row": 1, "text": "The door swung open.", "reason": "明确主语"}]
    }
    submit("refine", "精修选中 1 段", "The door swung open.", None)
    assert not errors, errors
    print(
        "PASS removed profile blocks submission until an explicit reset to the live default"
    )


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            context = browser.new_context(viewport={"width": 390, "height": 812})
            run(context.new_page(), *installation)
        finally:
            browser.close()
