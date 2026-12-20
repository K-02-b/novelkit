"""Reach refinement mid-chapter and verify one-job instructions on loopback."""

import os
import shutil
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def reachable(control):
    # A sticky tool can be inside the viewport but under another toolbar.
    expect(control).to_be_in_viewport(ratio=0.98)
    assert control.evaluate("""el => {
        const r = el.getBoundingClientRect()
        return el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2))
    }"""), control


def run(page, root, base, model):
    errors, requests = [], []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    api = base + "/api/works/" + quote(BOOK, safe="")
    page.on(
        "request", lambda r: requests.append(r) if r.url == api + "/refine" else None
    )
    work = root / "works" / BOOK
    source = ["薄雾笼罩了港口。"] * 36
    target = ["Mist covered the harbour."] * len(source)
    source[17] = "一叶红帆出现在海面上。"
    target[17] = "A red sail appeared on the water."
    (work / "1_origin.txt").write_text("\n".join(source), encoding="utf-8")
    chapter = work / "1_translated.txt"
    chapter.write_text("\n".join(target), encoding="utf-8")
    saved = "保留港口的英式拼写。"
    selected = "红帆出现要更突然。"
    whole = "全章使用简短的过去式句子。"

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    assert page.request.post(
        base + "/api/settings/credentials",
        data={
            "API_BASE_URL": f"http://127.0.0.1:{model.server_port}/v1",
            "API_MODEL": "test-model",
            "API_KEY": "test-key",
        },
    ).ok
    assert page.request.post(
        api + "/snippets", data={"kind": "refine", "text": saved}
    ).ok
    page.goto(base + "/#/work/" + quote(BOOK, safe="") + "/reader/1")
    expect(page.locator(".parallel")).to_have_count(len(source))
    button("翻译选项").click()
    page.get_by_label("跨章检索 RAG").uncheck()
    button("完成").click()

    # Do not let Playwright scroll the action bar into view on our behalf.
    row = page.locator('.parallel[data-row="18"]')
    page.locator('.parallel[data-row="28"]').evaluate(
        "el => el.scrollIntoView({block:'center'})"
    )
    assert page.evaluate("scrollY > innerHeight")
    for name in ("选择段落", "精修整章", "精修模型"):
        reachable(button(name))
    search = page.get_by_role("searchbox", name="本章搜索")
    if not search.is_visible():
        reachable(button("查找本章"))
        button("查找本章").click()
    search.fill("红帆")
    search.press("Enter")
    reachable(row.locator("mark.current"))
    search.press("Escape")
    if button("查找本章").is_visible():
        search.press("Escape")
    reachable(button("选择段落"))
    button("选择段落").click()
    reachable(row.locator(".pick"))
    row.locator(".pick").click()
    button("定位已选段落").click()
    reachable(row.locator(".pick"))

    field = page.get_by_role("textbox", name="本次精修意见")
    start = button("开始精修")

    def open_refine(label):
        reachable(button(label))
        button(label).click()
        expect(field).to_have_value("")
        reachable(field)
        reachable(start)
        assert field.evaluate(
            "el => el.closest('dialog').scrollWidth <= el.closest('dialog').clientWidth + 1"
        )
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    def submit(rows, feedback):
        if feedback:
            field.fill(feedback)
        before = len(model.calls)
        model.result = {
            "revisions": [
                {"row": n, "text": target[n - 1], "reason": "调整节奏。"}
                for n in rows or range(1, len(target) + 1)
            ]
        }
        with page.expect_response(api + "/refine") as response:
            start.click()
        result = response.value
        assert result.ok, result.text()
        payload = result.request.post_data_json
        assert payload["rows"] == rows
        assert payload.get("feedback", "") == feedback
        job = wait_for_job(page, base, result.json()["job"])
        assert job["state"] == "done", job
        assert len(model.calls) == before + 1
        prompt = "\n".join(m["content"] for m in model.calls[-1]["messages"])
        assert saved in prompt
        for instruction in (selected, whole):
            assert (instruction in prompt) == (instruction == feedback)
        assert chapter.read_text(encoding="utf-8").splitlines() == target
        expect(button("精修整章")).to_be_enabled()

    open_refine("精修选中 1 段")
    field.fill("意见" * 1000)
    expect(start).to_be_enabled()
    field.fill("意见" * 1000 + "。")
    expect(start).to_be_disabled()
    field.press("Control+Enter")
    expect(field).to_be_visible()
    field.fill("暂不提交这条建议。")
    field.press("Escape")
    expect(field).not_to_be_visible()
    expect(row.locator("input")).to_be_checked()
    assert not requests and not model.calls
    open_refine("精修选中 1 段")
    target[17] = "A red sail flashed into view."
    submit([18], selected)
    expect(row.locator(".en p")).to_have_text(target[17])
    reachable(row.locator(".pick"))
    open_refine("精修整章")
    target[0] = "Fog veiled the harbour."
    submit([], whole)
    expect(page.locator(".en p").first).to_have_text(target[0])
    open_refine("精修整章")
    submit([], "")
    assert page.request.get(api + "/snippets").json()["snippets"]["refine"] == saved
    stored = page.evaluate("JSON.stringify([localStorage, sessionStorage])")
    assert selected not in stored and whole not in stored
    assert not errors, errors
    print(
        "PASS sticky tools, selection, search and one-job feedback",
        page.viewport_size["width"],
    )


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            for width in (320, 1360):
                with fixture() as installation:
                    page = browser.new_page(viewport={"width": width, "height": 812})
                    run(page, *installation)
                    page.close()
        finally:
            browser.close()
