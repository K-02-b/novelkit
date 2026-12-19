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
        if group in self.server.catalogs:
            rows = self.server.catalogs[group]
            if rows is None:
                # Provider errors may echo secrets. The browser must not see them.
                self.send_error(503, KEYS[group])
            else:
                self.reply({"object": "list", "data": rows})
            return
        quick = {"id": group + "-quick", "object": "model"}
        long_model = {"id": group + "-long", "object": "model"}
        if group == "draft":
            long_model.update(
                architecture={
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                },
                context_length=self.server.draft_context,
                max_input_tokens=120000,
                max_output_tokens=8000,
            )
        else:
            quick["capabilities"] = {"vision": True, "image_generation": True}
        # The same ID has different capabilities on the two services.
        shared = {"id": "shared", "image_output": group == "proof"}
        self.reply(
            {
                "object": "list",
                "data": [quick, long_model, quick, shared],
            }
        )

    def do_POST(self):
        self.check_group()
        super().do_POST()


def run(page, root, base, model):
    model.RequestHandlerClass = ProfileModel
    model.received = []
    model.catalogs = {}
    model.draft_context = 128000
    api = base + "/api/settings/credentials"
    errors, confirmations = [], []

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", confirm)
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
            # A standby group also has a delete action inside its advanced settings.
            limit = 3 if button("删除此配置组").is_visible() else 2
            assert form.locator("button:visible").count() <= limit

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

    def refresh_saved(group_id, *, prune=False, ok=True):
        before = status()
        confirmations.clear()
        count = len(model.received)
        with page.expect_response(
            lambda r: r.url == api + "/refresh" and r.request.method == "POST"
        ) as event:
            reload_models.click()
        response = event.value
        data = response.request.post_data_json
        assert set(data) <= {"id", "version", "prune"}
        assert data["id"] == group_id and data["version"] == before["version"]
        assert data.get("prune", False) is prune
        assert len(confirmations) == int(prune)
        assert len(model.received) == count + 1 and model.received[-1][1]
        no_keys(response.text())
        expect(reload_models).to_be_enabled()
        expect(groups).to_have_value(group_id)
        expect(button("保存更改")).not_to_be_visible()
        expect(password).to_have_value("")
        no_keys(page.content())
        no_keys(page.evaluate("JSON.stringify([localStorage, sessionStorage])"))
        assert response.ok == ok and response.json()["ok"] == ok
        after = status()
        assert after["active_id"] == before["active_id"]
        if ok:
            assert after["version"] == response.json()["status"]["version"]
        else:
            assert after == before
        return response.json()

    def combo_menu(target_page=page):
        return target_page.get_by_role("listbox", name="当前模型选项")

    def pick_model(value, *, target_page=page, target_input=None, search_text=None):
        inp = target_input or target_page.get_by_label("当前模型", exact=True)
        inp.click()
        menu = combo_menu(target_page)
        expect(menu).to_be_visible()
        if search_text is not None:
            inp.fill(search_text)
        menu.locator(f'[role="option"][data-value="{value}"]').click()
        expect(inp).to_have_value(value)

    def combo_has(value, count=1, *, target_page=page, target_input=None):
        inp = target_input or target_page.get_by_label("当前模型", exact=True)
        inp.click()
        menu = combo_menu(target_page)
        expect(menu).to_be_visible()
        expect(menu.locator(f'[role="option"][data-value="{value}"]')).to_have_count(
            count
        )
        inp.press("Escape")
        expect(menu).to_have_count(0)

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    page.goto(base + "/#/settings")
    password = page.locator("input[type=password]")
    form = page.locator("form").filter(has=password)
    groups = label("配置组")
    models = label("当前模型")
    summary = form.locator(".model-capabilities")
    reload_models = button("重新拉取模型列表")
    expect(form).to_be_visible()
    fill("draft", "原文初译")
    layouts()
    first = submit("保存模型配置")["status"]["active_id"]
    expect(groups).to_have_value(first)
    assert not model.received
    assert status()["keys"]["API_BASE_URL"]["value"] == model_url("draft")
    draft = submit("验证连接", verify=True)
    assert all(v is None for v in draft["capabilities"]["draft-quick"].values())
    assert draft["capabilities"]["draft-long"] == {
        "image_input": True,
        "image_output": False,
        "text_input": True,
        "text_output": True,
        "context_length": 128000,
        "max_input_tokens": 120000,
        "max_output_tokens": 8000,
    }
    expect(summary).to_contain_text("模型能力未知")
    # Initial focus shows all models; case-insensitive substring filters and highlights
    models.click()
    expect(
        combo_menu().locator('[role="option"][data-value="draft-long"]')
    ).to_have_count(1)
    expect(
        combo_menu().locator('[role="option"][data-value="draft-quick"]')
    ).to_have_count(1)
    expect(
        combo_menu().locator('[data-value="draft-quick"] .combo-meta')
    ).to_have_count(0)
    expect(combo_menu().locator('[data-value="draft-long"] .combo-meta')).to_have_text(
        "可识图 · 不支持生图 · 上下文 128K"
    )
    models.fill("LONG")
    expect(
        combo_menu().locator('[role="option"][data-value="draft-long"]')
    ).to_have_count(1)
    expect(
        combo_menu().locator('[role="option"][data-value="draft-quick"]')
    ).to_have_count(0)
    expect(combo_menu().locator("mark")).to_have_text("long")
    # Pick via click and save
    combo_menu().locator('[role="option"][data-value="draft-long"]').click()
    expect(models).to_have_value("draft-long")
    expect(summary).to_contain_text(
        "图像输入 支持 · 图像输出 不支持 · 上下文 128,000 token"
    )
    expect(summary).to_contain_text("输入上限 120,000 token · 输出上限 8,000 token")
    submit("保存更改")
    assert model.received == [("/draft/v1/models", True)]
    print("PASS model discovery, deduplication and key isolation during initial setup")

    page.reload()
    expect(summary).to_contain_text("上下文 128,000 token")
    saved = status()["profiles"][0]
    assert saved["capabilities"] == draft["capabilities"]
    assert saved["capabilities_source"] == draft["capabilities_source"]
    # Metadata changes alone must be saveable without changing any models.
    expand()
    label("接口协议").select_option("openai_responses")
    expect(summary).to_contain_text("模型能力未知")
    label("接口协议").select_option("openai_chat")
    expect(summary).to_contain_text("上下文 128,000 token")
    label("API 地址").fill(model_url("proof"))
    expect(summary).to_contain_text("模型能力未知")
    expect(reload_models).not_to_be_visible()
    expect(button("刷新模型列表")).to_be_disabled()
    label("API 地址").fill(model_url("draft"))
    expect(summary).to_contain_text("上下文 128,000 token")
    expect(button("保存更改")).not_to_be_visible()
    form.locator("summary").click()
    model.draft_context = 256000
    refreshed = refresh_saved(first)
    assert refreshed["changed"] and refreshed["added"] == refreshed["removed"] == 0
    expect(summary).to_contain_text("上下文 256,000 token")
    updated = refreshed["status"]["profiles"][0]
    assert updated["models"] == saved["models"]
    assert updated["capabilities"]["draft-long"]["context_length"] == 256000
    page.reload()
    expect(summary).to_contain_text("上下文 256,000 token")
    assert not refresh_saved(first)["changed"]
    for invalid in ([], None):
        model.catalogs["draft"] = invalid
        refresh_saved(first, ok=False)
        expect(models).to_have_value("draft-long")
        expect(summary).to_contain_text("上下文 256,000 token")
        combo_has("draft-quick")
    del model.catalogs["draft"]
    print("PASS saved metadata refresh, no-op, empty and failed catalog isolation")

    groups.select_option("")
    fill("proof", "逐章校对")
    # Simulate a legacy group whose IDs already match the service exactly but
    # whose image support was never recorded.
    extra = label("更多可选模型")
    extra.fill("proof-long\nshared")
    layouts()
    standby = submit("仅保存配置组")["status"]
    second = standby["profiles"][1]["id"]
    assert second and second != first
    assert standby["active_id"] == first
    expect(groups).to_have_value(second)
    expect(models).to_have_value("proof-quick")
    expect(form).to_contain_text("全局默认 · 原文初译")
    expect(button("启用此配置组")).to_have_attribute("type", "button")
    # Implicit submission of an unchanged standby profile must do nothing.
    expand()
    confirmations.clear()
    label("配置组名称").press("Enter")
    assert not confirmations and status() == standby
    assert submit("启用此配置组")["status"]["active_id"] == second
    assert "原文初译" in confirmations[-1] and "逐章校对" in confirmations[-1]
    page.reload()
    expect(groups).to_have_value(second)
    expect(models).to_have_value("proof-quick")
    expect(summary).to_contain_text("模型能力未知")
    combo_has("proof-long")
    combo_has("draft-long", 0)
    expect(password).to_have_value("")
    expect(reload_models).to_be_visible()
    expect(form.get_by_role("button")).to_have_count(2)
    layouts()
    legacy = status()["profiles"][1]
    assert not legacy["capabilities"]
    expect(label("模型 ID")).not_to_be_visible()
    refreshed = refresh_saved(second)
    assert refreshed["changed"] and refreshed["added"] == refreshed["removed"] == 0
    profile = refreshed["status"]["profiles"][1]
    assert profile["models"] == legacy["models"]
    assert profile["capabilities"]["proof-quick"]["image_input"] is True
    assert profile["capabilities"]["proof-quick"]["image_output"] is True

    def expect_image_badges():
        expect(summary).to_contain_text("图像输入 支持 · 图像输出 支持")
        models.click()
        badges = combo_menu().locator('[data-value="proof-quick"] .combo-meta')
        expect(badges).to_contain_text("可识图")
        expect(badges).to_contain_text("可生图")
        models.press("Escape")

    expect_image_badges()
    page.reload()
    expect_image_badges()
    print("PASS image capability backfill with unchanged model IDs and no manual save")

    expand()
    label("API 地址").fill(model_url("draft"))
    expect(password).to_have_value("")
    assert password.evaluate("el => el.required && !el.checkValidity()")
    label("API 地址").fill(model_url("proof"))
    form.locator("summary").click()
    assert status()["keys"]["API_BASE_URL"]["value"] == model_url("proof")
    submit("验证连接", verify=True)
    assert model.received[-1] == ("/proof/v1/models", True)
    expect(summary).to_have_text("图像输入 支持 · 图像输出 支持 · 上下文 未知")
    expand()
    extra.fill(extra.input_value() + "\nproof-dialogue\nproof-narrative")
    submit("保存更改")
    combo_has("proof-narrative")
    pick_model("shared")
    expect(summary).to_contain_text("图像输出 支持")
    groups.select_option(first)
    expect(models).to_have_value("draft-long")
    expect(summary).to_contain_text("上下文 256,000 token")
    pick_model("shared")
    expect(summary).to_contain_text("图像输出 不支持")
    pick_model("draft-long")
    assert status()["active_id"] == second
    submit("启用此配置组")
    page.reload()
    expect(groups).to_have_value(first)
    expect(models).to_have_value("draft-long")
    expect(summary).to_contain_text("上下文 256,000 token")
    assert len(status()["profiles"]) == 2
    print(
        "PASS independent model lists, explicit switching, persistence and compact mobile layout"
    )

    # A separate context has no desktop cookies, local storage or session storage.
    # Both devices use the same panel, with no hard reload after the initial login.
    phone_context = page.context.browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    try:
        phone = phone_context.new_page()
        phone.set_default_timeout(8000)
        phone.on("pageerror", lambda exc: errors.append(str(exc)))
        phone.goto(base)
        phone.locator("input[name=token]").fill(TOKEN)
        phone.get_by_role("button", name="进入面板").click()
        expect(phone.locator(".work")).to_have_count(2)
        phone.goto(base + "/#/settings")
        mobile_groups = phone.get_by_label("配置组", exact=True)
        mobile_models = phone.get_by_label("当前模型", exact=True)
        expect(mobile_groups).to_have_value(first)
        expect(mobile_models).to_have_value("draft-long")
        expect(phone.locator(".model-capabilities")).to_contain_text(
            "上下文 256,000 token"
        )

        # Save a change to a standby group without switching every other device.
        mobile_groups.select_option(second)
        phone.locator(".model-config summary").click()
        mobile_name = phone.get_by_label("配置组名称", exact=True)
        mobile_name.fill("备用校对")
        expect(phone.get_by_role("button", name="仅保存配置组")).to_be_visible()
        expect(phone.get_by_role("button", name="启用此配置组")).to_have_count(0)
        with phone.expect_response(
            lambda r: r.url == api and r.request.method == "POST"
        ) as renamed:
            mobile_name.press("Enter")
        assert renamed.value.request.post_data_json["activate"] is False
        assert renamed.value.json()["status"]["active_id"] == first
        expect(mobile_groups).to_have_value(second)
        expect(mobile_models).to_have_value("proof-quick")
        expect(mobile_groups.locator(f'option[value="{second}"]')).to_have_text(
            "备用校对"
        )
        assert status()["active_id"] == first
        expect(phone.locator("input[type=password]")).to_have_value("")
        phone.once("dialog", lambda d: d.dismiss())
        phone.get_by_role("button", name="启用此配置组").click()
        assert status()["active_id"] == first
        phone.on("dialog", confirm)
        print(
            "PASS Enter saves standby edits without switching, explicit activation can be cancelled"
        )

        def activate_on_phone(profile_id):
            mobile_groups.select_option(profile_id)
            with phone.expect_response(
                lambda r: r.url == api and r.request.method == "POST"
            ) as event:
                phone.get_by_role("button", name="启用此配置组").click()
            response = event.value
            no_keys(response.text())
            assert response.request.post_data_json["action"] == "activate_profile"
            assert response.ok and response.json()["status"]["active_id"] == profile_id
            expect(phone.get_by_role("button", name="验证连接")).to_be_visible()
            expect(phone.locator("input[type=password]")).to_have_value("")
            no_keys(phone.evaluate("JSON.stringify([localStorage, sessionStorage])"))

        activate_on_phone(second)
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(groups).to_have_value(second)
        expect(models).to_have_value("proof-quick")
        expect(summary).to_contain_text("图像输出 支持")
        combo_has("proof-dialogue", 1)
        combo_has("draft-long", 0)
        expect(password).to_have_value("")
        no_keys(page.content())
        print("PASS desktop refocus picks up the phone's active group and model list")

        pick_model("proof-dialogue", search_text="dial")
        expect(summary).to_contain_text("模型能力未知")
        expect(button("保存更改")).to_be_visible()
        old_version = status()["version"]
        activate_on_phone(first)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(button("重新加载")).to_be_visible()
        expect(groups).to_have_value(second)
        expect(models).to_have_value("proof-dialogue")
        expect(button("保存更改")).not_to_be_visible()
        # A request sent before the UI noticed the change must also fail.
        stale = page.request.post(
            api,
            data={
                "action": "activate_profile",
                "id": second,
                "version": old_version,
                "model": "proof-dialogue",
            },
        )
        no_keys(stale.text())
        assert stale.status == 409
        expect(models).to_have_value("proof-dialogue")
        fresh = status()
        assert fresh["active_id"] == first
        assert (
            next(p["model"] for p in fresh["profiles"] if p["id"] == second)
            == "proof-quick"
        )
        button("重新加载").click()
        expect(groups).to_have_value(first)
        expect(models).to_have_value("draft-long")
        expect(button("重新加载")).not_to_be_visible()
        no_keys(page.evaluate("JSON.stringify([localStorage, sessionStorage])"))
        print(
            "PASS unsaved desktop edits survive refocus and stale writes are rejected"
        )
    finally:
        phone_context.close()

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
    # A stale provider catalog must not change the selected model or silently
    # prune entries. The old catalog and two manual IDs were saved separately.
    expect(label("模型 ID")).not_to_be_visible()
    layouts()
    model.catalogs["proof"] = [
        {"id": "proof-next", "context_length": 64000},
        {"id": "shared", "image_output": True},
    ]
    before = status()["profiles"][0]
    refreshed = refresh_saved(second)
    assert model.received[-1] == ("/proof/v1/models", True)
    assert refreshed["added"] == 1 and refreshed["removed"] == 0
    assert refreshed["missing"] == 1 and refreshed["missing_current"]
    expect(models).to_have_value("proof-quick")
    combo_has("proof-long")
    combo_has("proof-next")
    expand()
    prune = label("移除服务商未返回的旧模型")
    expect(prune).not_to_be_checked()
    prune.check()
    cleaned = refresh_saved(second, prune=True)
    assert cleaned["removed"] == 1 and cleaned["missing_current"]
    assert status()["profiles"][0] == before
    page.reload()
    expect(groups).to_have_value(first)
    groups.select_option(second)
    expect(models).to_have_value("proof-quick")
    combo_has("proof-long", 0)
    for value in ("proof-next", "proof-quick", "proof-narrative", "proof-dialogue"):
        combo_has(value)
    assert not errors, errors
    del model.catalogs["proof"]
    print("PASS standby refresh and opt-in pruning preserve manual and current models")
    expand()
    layouts()
    submit("删除此配置组")
    page.reload()
    expect(groups).to_have_value(first)
    expect(groups.locator(f'option[value="{second}"]')).to_have_count(0)
    expect(models).to_have_value("draft-long")
    assert [p["id"] for p in status()["profiles"]] == [first]

    # Verify protocol guidance, DashScope URL normalization fix, and auto model discovery before save
    groups.select_option("")
    expand()
    label("配置组名称").fill("阿里云测试")
    label("API 地址").fill("https://dashscope.aliyuncs.com/api/v1")
    expect(page.get_by_text("检测到阿里云 DashScope 原生地址")).to_be_visible()
    page.get_by_text(
        "一键修正为 https://dashscope.aliyuncs.com/compatible-mode/v1"
    ).click()
    expect(label("API 地址")).to_have_value(
        "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    expect(label("接口协议")).to_have_value("dashscope")
    expect(
        page.get_by_text(
            "POST https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
        )
    ).to_be_visible()

    # Auto-fetch models when Base URL + API Key are entered with empty Model ID
    label("接口协议").select_option("openai_chat")
    label("API 地址").fill(model_url("proof"))
    password.fill(KEYS["proof"])
    expect(models).to_have_value("proof-quick")
    expect(summary).to_have_text("图像输入 支持 · 图像输出 支持 · 上下文 未知")
    combo_has("proof-long", 1)
    combo_has("proof-quick", 1)
    assert model.received[-1] == ("/proof/v1/models", True)

    # Clear button (×), keyboard ArrowDown/Enter selection, Escape/blur restore, and custom model fallback
    models.click()
    form.locator('[aria-label="清空模型搜索"]').first.click()
    expect(models).to_have_value("")
    models.press("ArrowDown")
    models.press("Enter")
    expect(models).to_have_value("proof-long")
    expect(summary).to_contain_text("模型能力未知")
    # Typing an unmatched substring shows "无匹配模型" + "使用自定义模型" and supports Enter selection
    models.click()
    models.fill("my-custom-qwen")
    expect(combo_menu().get_by_text("无匹配模型")).to_be_visible()
    expect(combo_menu().get_by_text("使用自定义模型：my-custom-qwen")).to_be_visible()
    models.press("Enter")
    expect(models).to_have_value("my-custom-qwen")
    # Clearing then clicking outside restores previous selected model
    models.click()
    form.locator('[aria-label="清空模型搜索"]').first.click()
    expect(models).to_have_value("")
    page.locator("h2").first.click()
    expect(models).to_have_value("my-custom-qwen")
    # Verify 390px mobile viewport has no horizontal overflow with combobox dropdown open
    page.set_viewport_size({"width": 390, "height": 844})
    models.click()
    expect(combo_menu()).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    models.press("Escape")
    page.set_viewport_size({"width": 1360, "height": 840})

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
