"""Follow one-off translation notes from the reader to a loopback model."""

import os
import shutil
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import TEXT_MODEL, profiles
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    api = base + "/api/works/" + quote(BOOK, safe="")
    work = root / "works" / BOOK
    chapter = work / "2_translated.txt"
    (work / "2_origin.txt").write_text(
        "门开了。\n风吹落了树叶。\n门又开了。", encoding="utf-8"
    )
    errors, requests = [], []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "request",
        lambda r: (
            requests.append(r)
            if r.url in (api + "/translate", api + "/retranslate")
            else None
        ),
    )

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    state, ids = profiles(page, base + "/api/settings/credentials", model)
    default_model = next(
        p["model"] for p in state["profiles"] if p["id"] == ids["global"]
    )
    saved = {"translate": "全书统一使用过去时。", "retranslate": "保留原段的节奏。"}
    for kind, text in saved.items():
        assert page.request.post(
            api + "/snippets", data={"kind": kind, "text": text}
        ).ok
    snippets = page.request.get(api + "/snippets").json()["snippets"]
    page.goto(base + "/#/work/" + quote(BOOK, safe="") + "/reader/2")
    expect(button("翻译本章")).to_be_enabled()
    button("翻译选项").click()
    page.get_by_label("跨章检索 RAG").uncheck()
    button("完成").click()

    first = "初次开门要安静。\n保持简短。"
    selected = "突出风的力度。"
    rewrite = "让开门的动作更突然。"
    cancelled = "不要提交这条意见。"
    notes = (first, selected, rewrite, cancelled)
    target = [
        "The door opened.",
        "The wind scattered leaves.",
        "The door opened again.",
    ]
    dialog = page.get_by_role("dialog")

    def open_task(label, action):
        button(label).click()
        field = dialog.get_by_role("textbox", name=f"本次{action}意见")
        start = button("开始" + action)
        expect(field).to_have_value("")
        expect(field).to_be_in_viewport(ratio=0.98)
        expect(start).to_be_in_viewport(ratio=0.98)
        assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        expect(dialog).to_contain_text(
            TEXT_MODEL if action == "重译" else default_model
        )
        if label != "翻译本章":
            expect(dialog).to_contain_text("备份")
        return field, start

    def submit(label, note, *, rows=None):
        action = "重译" if rows else "翻译"
        kind = "retranslate" if rows else "translate"
        field, start = open_task(label, action)
        field.fill("  " + note + "  ")
        if rows:
            model.result = {
                "translations": [{"row": r, "text": target[r - 1]} for r in rows]
            }
        else:
            model.result = {"translated_content": "\n".join(target)}
        before = len(model.calls)
        with page.expect_response(api + "/" + kind) as response:
            start.click()
        result = response.value
        assert result.ok, result.text()
        payload = result.request.post_data_json
        assert payload.get("feedback") == (note or None)
        if rows:
            assert payload["rows"] == rows and payload["profile_id"] == ids["text"]
        else:
            assert payload["force"] is (label == "重新翻译本章")
        job = wait_for_job(page, base, result.json()["job"])
        assert job["state"] == "done", job
        assert len(model.calls) == before + 1
        call = model.calls[-1]
        assert call["model"] == (TEXT_MODEL if rows else default_model)
        prompt = "\n".join(m["content"] for m in call["messages"])
        assert (f"【本次{action}意见】" in prompt) == bool(note)
        for key, instruction in saved.items():
            assert (instruction in prompt) == (key == kind)
        for text in notes:
            assert prompt.count(text) == int(text == note)
        assert chapter.read_text(encoding="utf-8").splitlines() == target
        expect(page.locator(".en p")).to_have_text(target, timeout=12000)
        expect(button("选择段落")).to_be_enabled()

    field, start = open_task("翻译本章", "翻译")
    field.fill("风" * 2001)
    expect(start).to_be_disabled()
    field.fill(cancelled)
    dialog.get_by_role("button", name="取消", exact=True).click()
    expect(dialog).not_to_be_visible()
    assert not requests and not model.calls and not chapter.exists()
    submit("翻译本章", first)

    button("选择段落").click()
    row = page.get_by_label("选择第 2 行", exact=True)
    row.check()
    button("局部重译模型").click()
    page.locator(
        f'button[data-profile="{ids["text"]}"][data-model="{TEXT_MODEL}"]'
    ).click()
    field, _ = open_task("局部重译", "重译")
    field.fill(cancelled)
    field.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(row).to_be_checked()
    assert len(requests) == len(model.calls) == 1
    target[1] = "A gust tore the leaves away."
    submit("局部重译", selected, rows=[2])

    button("更多操作").click()
    target[0] = "The door flew open."
    submit("重新翻译本章", rewrite)
    button("选择段落").click()
    row.check()
    target[1] = "The wind blew the leaves away."
    submit("局部重译", "", rows=[2])

    assert len(requests) == len(model.calls) == 4
    assert page.request.get(api + "/snippets").json()["snippets"] == snippets
    stored = page.evaluate("JSON.stringify([localStorage, sessionStorage])")
    logs = list((root / "log" / "panel_jobs").glob("*.log"))
    assert len(logs) == 4
    log_text = "\n".join(path.read_text(encoding="utf-8") for path in logs)
    for line in "\n".join(notes).splitlines():
        assert line not in stored and line not in log_text
    assert not errors, errors
    print(
        "PASS chapter and row feedback, cancellation and isolation",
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
