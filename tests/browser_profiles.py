"""Check model profile isolation using a temporary panel and a loopback model."""

from __future__ import annotations

import os
import shutil
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_webpanel import BOOK, TOKEN, FakeModel, fixture
from playwright.sync_api import expect, sync_playwright

KEYS = {"draft": "fake-DRAFT-key-only", "proof": "fake-PROOF-key-only"}


class ProfileModel(FakeModel):
    def check_group(self):
        group = self.path.split("/")[1]
        correct = (
            group in KEYS and self.headers["Authorization"] == "Bearer " + KEYS[group]
        )
        self.server.received.append((self.path, correct))
        return group

    def do_GET(self):
        group = self.check_group()
        self.reply(
            {
                "object": "list",
                "data": [
                    {"id": group + "-" + name, "object": "model"}
                    for name in ("quick", "long", "quick")
                ],
            }
        )

    def do_POST(self):
        self.check_group()
        super().do_POST()


def run(page, root, base, model):
    model.RequestHandlerClass = ProfileModel
    model.received = []
    api = base + "/api/settings/credentials"
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.set_default_timeout(8000)
    expect.set_options(timeout=8000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def label(name):
        return page.get_by_label(name, exact=True)

    def no_keys(data):
        assert all(secret not in data for secret in KEYS.values()), (
            "profile secret exposed"
        )

    def model_url(group):
        return f"http://127.0.0.1:{model.server_port}/{group}/v1"

    def submit(name, *, verify=False):
        target = api + ("/verify" if verify else "")
        with page.expect_response(
            lambda r: r.url == target and r.request.method == "POST"
        ) as event:
            button(name).click()
        response = event.value
        no_keys(response.text())
        assert response.ok and response.json()["ok"], name
        expect(password).to_have_value("")
        no_keys(page.content())
        no_keys(page.evaluate("JSON.stringify([localStorage, sessionStorage])"))
        return response.json()

    def layouts():
        for width in (320, 390, 1360):
            page.set_viewport_size({"width": width, "height": 840})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            ), width
            assert form.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
            assert form.locator("button:visible").count() <= 2

    def expand():
        if not label("模型 ID").is_visible():
            form.locator("summary").click()

    def fill(group, name):
        expand()
        label("配置组名称").fill(name)
        label("API 地址").fill(model_url(group))
        label("模型 ID").fill(group + "-quick")
        expect(password).to_have_value("")
        password.fill(KEYS[group])

    def status():
        response = page.request.get(api)
        no_keys(response.text())
        assert response.ok
        return response.json()

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    page.goto(base + "/#/settings")
    password = page.locator("input[type=password]")
    form = page.locator("form").filter(has=password)
    groups = label("配置组")
    models = label("当前模型")
    expect(form).to_be_visible()
    fill("draft", "原文初译")
    layouts()
    first = submit("保存模型配置")["status"]["active_id"]
    expect(groups).to_have_value(first)
    assert not model.received
    assert status()["keys"]["API_BASE_URL"]["value"] == model_url("draft")
    submit("验证连接", verify=True)
    expect(models.locator("option[value=draft-long]")).to_have_count(1)
    expect(models.locator("option[value=draft-quick]")).to_have_count(1)
    models.select_option("draft-long")
    submit("保存更改")
    assert model.received == [("/draft/v1/models", True)]
    print("PASS model discovery, deduplication and key isolation during initial setup")

    groups.select_option("")
    fill("proof", "逐章校对")
    label("更多可选模型").fill("proof-dialogue\nproof-narrative")
    layouts()
    second = submit("保存并启用")["status"]["active_id"]
    assert second and second != first
    page.reload()
    expect(groups).to_have_value(second)
    expect(models).to_have_value("proof-quick")
    expect(models.locator("option[value=proof-narrative]")).to_have_count(1)
    expect(models.locator("option[value=draft-long]")).to_have_count(0)
    expect(password).to_have_value("")
    expect(form.get_by_role("button")).to_have_count(1)
    layouts()
    expand()
    label("API 地址").fill(model_url("draft"))
    expect(password).to_have_value("")
    assert password.evaluate("el => el.required && !el.checkValidity()")
    label("API 地址").fill(model_url("proof"))
    form.locator("summary").click()
    assert status()["keys"]["API_BASE_URL"]["value"] == model_url("proof")
    submit("验证连接", verify=True)
    assert model.received[-1] == ("/proof/v1/models", True)
    submit("保存更改")
    groups.select_option(first)
    expect(models).to_have_value("draft-long")
    assert status()["active_id"] == second
    submit("启用此配置组")
    page.reload()
    expect(groups).to_have_value(first)
    expect(models).to_have_value("draft-long")
    assert len(status()["profiles"]) == 2
    print(
        "PASS independent model lists, explicit switching, persistence and compact mobile layout"
    )

    assert status()["keys"]["API_BASE_URL"]["value"] == model_url("draft")
    model.result = {
        "translated_content": [
            "The door opened.",
            "Leaves fell.",
            "The door opened again.",
        ]
    }
    response = page.request.post(
        base + "/api/works/" + quote(BOOK, safe="") + "/translate",
        data={"chapter": 2, "rag": False},
    )
    assert response.ok
    state = wait_for_job(page, base, response.json()["job"])
    assert state["state"] == "done", state
    assert model.calls[-1]["model"] == "draft-long"
    assert model.received[-1] == ("/draft/v1/chat/completions", True)
    assert all(valid for _, valid in model.received)
    assert "Leaves fell." in (root / "works" / BOOK / "2_translated.txt").read_text(
        encoding="utf-8"
    )

    groups.select_option(second)
    if not button("删除此配置组").is_visible():
        expand()
    layouts()
    submit("删除此配置组")
    page.reload()
    expect(groups).to_have_value(first)
    expect(groups.locator(f'option[value="{second}"]')).to_have_count(0)
    expect(models).to_have_value("draft-long")
    assert [p["id"] for p in status()["profiles"]] == [first]
    assert not errors, errors
    print(
        "PASS real translation subprocess uses selected model and key, deletion leaves active profile intact"
    )


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(), *installation)
        finally:
            browser.close()
