"""Launch story analysis from the shelf using a non-active profile on loopback."""

import json
import os
import shutil
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, LINES, TEXT_MODEL, CoverModel, profiles
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    model.RequestHandlerClass = CoverModel
    model.received = []
    fact = {
        "kind": "identity",
        "subject": "阿九",
        "paragraph": 2,
        "quote": "阿九是灯塔的守护者。",
        "value": "灯塔守护者",
    }
    model.result = {"facts": [fact]}
    for number, line in enumerate(LINES):
        path = root / "works" / BOOK / f"{number}_origin.txt"
        path.write_text(line + "\n" + fact["quote"], encoding="utf-8")

    creds = base + "/api/settings/credentials"
    observer = base + "/api/works/" + quote(BOOK, safe="") + "/observer"
    errors, requests, prompts = [], [], []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda request: requests.append(request.url))

    def confirm(dialog):
        prompts.append(dialog.message)
        dialog.accept()

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def submit(name):
        with page.expect_response(observer) as response:
            button(name).click()
        result = response.value
        assert result.ok, result.text()
        body = result.request.post_data_json
        assert body["profile_version"] == state["version"]
        assert body["profile_id"] == (group.input_value() or state["active_id"])
        assert body["model"] == choice.input_value()
        return result.json()

    page.on("dialog", confirm)
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    state, ids = profiles(page, creds, model)
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    page.wait_for_url("**/analysis")
    scope = page.get_by_label("分析范围", exact=True)
    expect(scope).to_have_value("all")
    expect(scope.locator('option[value="current"]')).to_have_count(0)
    scope.select_option("range")
    expect(page.get_by_label("起始章")).to_be_visible()
    scope.select_option("all")
    group = page.get_by_label("分析配置组", exact=True)
    choice = page.get_by_label("分析模型", exact=True)
    expect(group).to_have_value("")
    expect(group.locator("option:checked")).to_have_text("默认")
    start = button("开始分析 3 章")
    submit("估算用量")
    expect(start).to_be_visible()
    group.select_option(ids["text"])
    expect(start).not_to_be_visible()
    assert submit("估算用量")["estimate"]["model"] == "default-text"
    choice.click()
    page.locator(f'.combo-option[data-value="{TEXT_MODEL}"]').click()
    expect(start).not_to_be_visible()
    estimate = submit("估算用量")["estimate"]
    assert estimate["model"] == TEXT_MODEL and estimate["calls"] == 3
    assert not model.calls and not prompts
    for width in (1360, 390, 320):
        page.set_viewport_size({"width": width, "height": 840})
        expect(start).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator("main").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1"
        )
    print(
        "PASS shelf entry, mobile layout and preview invalidation on profile/model changes"
    )

    result = submit("开始分析 3 章")
    assert TEXT_MODEL in prompts[-1]
    job = wait_for_job(page, base, result["job"])
    assert job["state"] == "done", job
    assert model.received == [("/text/v1/chat/completions", True)] * len(LINES)
    for call, line in zip(model.calls, LINES, strict=True):
        assert call["model"] == TEXT_MODEL
        assert json.loads(call["messages"][-1]["content"]) == {
            "1": line,
            "2": fact["quote"],
        }
    assert page.request.get(creds).json() == state
    assert all(key not in json.dumps(job) for key in KEYS.values())
    panel = page.get_by_role("dialog", name="最近任务")
    expect(panel).not_to_be_visible()
    button("任务通知").click()
    expect(panel.get_by_role("link", name="查看逐章分析")).to_be_visible()
    expect(panel).to_contain_text("待审草稿")
    expect(panel).not_to_contain_text("--profile-stdin")
    expect(panel).not_to_contain_text("[面板] 命令")
    button("关闭任务通知").click()
    page.get_by_role("button", name="审核中心").click()
    expect(button("确认使用")).to_have_count(3)
    assert not any("/chapter/" in url for url in requests)
    print(
        "PASS standby credentials, all source chapters and review without opening a chapter"
    )

    page.reload()
    expect(page.get_by_text("待审核 · 3", exact=True)).to_be_visible()
    expect(button("审核中心")).to_have_attribute("aria-pressed", "true")
    button("逐章分析").click()
    expect(group).to_have_value(ids["text"])
    expect(choice).to_have_value(TEXT_MODEL)
    page.goto(base + "/#/work/" + quote("第二本") + "/analysis")
    expect(group).to_have_value("")
    expect(group.locator("option:checked")).to_have_text("默认")
    expect(choice).to_have_value("default-global")
    page.goto(base + "/#/work/" + quote(BOOK, safe="") + "/reader/2")
    button("记忆与校对").click()
    button("剧情记忆").click()
    expect(group).to_have_value(ids["text"])
    expect(choice).to_have_value(TEXT_MODEL)
    scope.select_option("current")
    estimate = submit("估算用量")["estimate"]
    assert estimate["skipped"] == 1 and estimate["calls"] == 0
    stored = page.evaluate("JSON.stringify([localStorage, sessionStorage])")
    assert all(key not in stored for key in KEYS.values())
    assert not errors, errors
    print("PASS saved book choice in both entry points and shared progress")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 840}), *installation)
        finally:
            browser.close()
