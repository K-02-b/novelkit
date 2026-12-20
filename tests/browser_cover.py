"""Offline browser test for a whole-book summary, reference images and cover history."""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_webpanel import BOOK, TOKEN, FakeModel, fixture
from PIL import Image
from playwright.sync_api import expect, sync_playwright

LINES = ("港口的第一场雾。", "阿九在岸边拾到一把铜钥匙。", "她用钥匙打开了灯塔的门。")
SUMMARY = "雾港的阿九拾起铜钥匙，终于推开灯塔的大门。"
BRIEF = "雾蓝色的港口，前景一把铜钥匙，远处是亮着暖光的灯塔。"
CHANGE = "在钥匙旁添一枚红色贝壳。"
TEXT_MODEL = "gpt-4o-mini"
IMAGE_MODEL = "gpt-image-1"
KEYS = {group: "fixture-only-" + group for group in ("global", "text", "art")}
COLORS = {
    "genre": (224, 142, 34),
    "original": (56, 92, 192),
    "draft": (0, 150, 100),
    "revised": (200, 45, 75),
}


def png(name):
    data = io.BytesIO()
    Image.new("RGB", (1024, 1536), COLORS[name]).save(data, format="PNG")
    return data.getvalue()


def identify(raw):
    """Check actual pixels even when the service has re-encoded an upload."""
    with Image.open(io.BytesIO(raw)) as image:
        rgb = image.convert("RGB").getpixel((image.width // 2, image.height // 2))
    for name, color in COLORS.items():
        if max(abs(a - b) for a, b in zip(rgb, color)) <= 4:
            return name
    raise AssertionError(f"Unexpected test image color {rgb}")


class CoverModel(FakeModel):
    def do_GET(self):
        group = self.path.split("/")[1]
        if (
            group not in ("text", "art")
            or self.path != f"/{group}/v1/models"
            or self.headers.get("Authorization") != "Bearer " + KEYS[group]
        ):
            self.send_error(403)
            return
        selected = TEXT_MODEL if group == "text" else IMAGE_MODEL
        self.reply(
            {
                "data": [
                    {"id": "default-" + group},
                    {"id": selected, "context_length": 131072},
                    {"id": group + "-new"},
                ]
            }
        )

    def do_POST(self):
        group = self.path.split("/")[1]
        valid = (
            group in KEYS
            and self.headers.get("Authorization") == "Bearer " + KEYS[group]
        )
        self.server.received.append((self.path, valid))
        if self.path == "/text/v1/chat/completions":
            if len(self.server.calls) == getattr(self.server, "fail_after", None):
                self.server.result = {"brief": "缺少摘要"}
            return super().do_POST()
        if self.path != "/art/v1/images/edits":
            self.send_error(400)
            return
        header = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        body = self.rfile.read(int(self.headers["Content-Length"]))
        message = BytesParser(policy=policy.default).parsebytes(header + body)
        parts, images = {}, []
        for part in message.iter_parts():
            field = part.get_param("name", header="content-disposition")
            if field in ("image[]", "image"):
                images.append(identify(part.get_payload(decode=True)))
            else:
                parts[field] = part.get_payload(decode=True).decode("utf-8")
        self.server.edits.append((parts, images))
        image = png("draft" if len(self.server.edits) == 1 else "revised")
        self.reply({"data": [{"b64_json": base64.b64encode(image).decode()}]})


def profiles(page, endpoint, model):
    """The book must be able to use two standby groups without activating either."""
    state = page.request.get(endpoint).json()
    ids = {}
    for group, choice in (
        ("global", "translator"),
        ("text", TEXT_MODEL),
        ("art", IMAGE_MODEL),
    ):
        response = page.request.post(
            endpoint,
            data={
                "action": "save_profile",
                "id": state["active_id"] if group == "global" else "",
                "name": group,
                "version": state["version"],
                "activate": group == "global",
                "base_url": f"http://127.0.0.1:{model.server_port}/{group}/v1",
                "api_key": KEYS[group],
                "protocol": "openai_chat",
                "model": "default-" + group,
                "models": ["default-" + group, choice],
            },
        )
        assert response.ok
        state = response.json()["status"]
        ids[group] = next(
            row["id"] for row in state["profiles"] if row["name"] == group
        )
    assert state["active_id"] == ids["global"]
    return state, ids


def run(page, root, base, model):
    model.RequestHandlerClass = CoverModel
    model.received, model.edits = [], []
    model.result = {"summary": SUMMARY, "brief": BRIEF}
    work = root / "works" / BOOK
    for n, line in enumerate(LINES):
        (work / f"{n}_origin.txt").write_text(line, encoding="utf-8")

    credentials = base + "/api/settings/credentials"
    api = base + "/api/works/" + quote(BOOK, safe="") + "/cover"
    page.set_default_timeout(10000)
    expect.set_options(timeout=10000)
    errors, confirmations = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on("dialog", confirm)
    studio = page.locator(".cover-studio")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def field(name):
        return page.get_by_label(name, exact=True)

    def pick(prefix, group, choice):
        field(prefix + "配置组").select_option(ids[group])
        selector = field(prefix + "模型")
        selector.click()
        selector.fill(choice[-4:])
        page.locator(f'.combo-option[data-value="{choice}"]').click()
        expect(selector).to_have_value(choice)

    def state():
        response = page.request.get(api)
        assert response.ok and response.json()["ok"]
        assert all(secret not in response.text() for secret in KEYS.values())
        return response.json()

    def action(name):
        return page.expect_response(
            lambda r: (
                r.url == api
                and r.request.method == "POST"
                and r.request.post_data_json.get("action") == name
            )
        )

    def generate(name, *, summary=False, completed=0):
        confirmations.clear()
        with action("summarize" if summary else "generate") as event:
            button(name).click()
        response = event.value
        assert response.ok, response.text()[:240]
        body = response.request.post_data_json
        assert set(body["settings"]["summary"]) == {"profile_id", "model"}
        assert set(body["settings"]["image"]) == {"profile_id", "model", "mode"}
        if summary:
            assert body["completed"] == completed
        else:
            assert "completed" not in body
        job = wait_for_job(page, base, response.json()["job"])
        assert job["state"] == "done", job
        chosen = TEXT_MODEL if summary else IMAGE_MODEL
        assert any(chosen in msg and "费用" in msg for msg in confirmations), (
            confirmations
        )
        return state()

    def upload(label, color):
        filename = color + ".png"
        with action("upload") as event:
            field(label).set_input_files(
                {"name": filename, "mimeType": "image/png", "buffer": png(color)}
            )
        assert event.value.ok, event.value.text()[:240]
        expect(button("删除参考图 " + filename)).to_be_visible()

    def layouts(name, *, compare=False):
        for width in (320, 390, 1360):
            page.set_viewport_size({"width": width, "height": 850})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            ), width
            assert studio.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
            if (folder := os.getenv("WORKFLOW_SHOTS")) and width != 320:
                expect(page.locator(".notice")).to_have_count(0)
                page.evaluate("window.scrollTo({ top: 0, behavior: 'instant' })")
                page.screenshot(
                    path=str(Path(folder) / f"cover-{name}-{width}.png"), full_page=True
                )
            if compare:
                pair = studio.locator(".cover-pair")
                expect(pair.locator("img")).to_have_count(2)
                assert pair.evaluate("""el => {
                    const [a,b] = [...el.querySelectorAll('img')].map(i => i.getBoundingClientRect())
                    return a.width > 0 && b.width > 0 && a.right <= b.left + 1 &&
                      Math.max(a.top,b.top) < Math.min(a.bottom,b.bottom)
                }"""), width

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    initial, ids = profiles(page, credentials, model)
    page.locator(".work").filter(has_text=BOOK).get_by_role(
        "button", name="作品管理"
    ).click()
    page.get_by_role("dialog").get_by_text("总结与封面", exact=True).click()
    expect(studio).to_be_visible()
    assert page.url.endswith("/cover")
    expect(field("总结配置组")).to_have_value("")
    expect(field("总结模型")).to_have_value("default-global")
    pick("总结", "text", TEXT_MODEL)
    layouts("new")
    assert not model.received
    result = generate("生成全书总结", summary=True)
    assert result["summary"] == SUMMARY and result["brief"] == BRIEF
    expect(field("全书总结")).to_have_value(SUMMARY)
    assert model.received == [("/text/v1/chat/completions", True)]
    (request,) = model.calls
    assert request["model"] == TEXT_MODEL
    prompt = json.dumps(request["messages"], ensure_ascii=False)
    assert all(line in prompt for line in LINES) and "The door opened" not in prompt
    print(
        "PASS whole-book summary reads all original chapters with its own saved model"
    )

    layouts("summary")
    button("封面设计").click()
    expect(field("美术描述")).to_have_value(BRIEF)
    pick("生图", "art", IMAGE_MODEL)
    studio.locator("summary").filter(has_text="高级设置").click()
    field("生图方式").select_option("images")
    upload("上传同品类封面", "genre")
    upload("上传同内容原图", "original")
    layouts("references")
    assert not model.edits
    result = generate("生成封面")
    parts, references = model.edits[0]
    assert parts["model"] == IMAGE_MODEL and BRIEF in parts["prompt"]
    assert sorted(references) == ["genre", "original"]
    assets = {asset["kind"]: asset for asset in result["assets"]}
    assert set(assets) == {"genre", "content", "generated"}
    first = assets["generated"]["id"]
    expect(field("查看封面")).to_have_value(first)
    field("对比原图").select_option(assets["content"]["id"])
    for alt, color in (("候选封面", "draft"), ("对比原图", "original")):
        image = studio.locator(f'img[alt="{alt}"]')
        expect(image).to_be_visible()
        assert (
            identify(page.request.get(image.evaluate("el => el.src")).body()) == color
        )
    layouts("compare", compare=True)
    print(
        "PASS both reference types reach the image model and phone comparison stays side by side"
    )

    original = assets["content"]["id"]
    with action("select") as event:
        button("选用这张原图").click()
    assert event.value.ok and state()["selected_id"] == original
    expect(field("查看封面")).to_have_value(first)
    with action("select") as event:
        button("设为正式封面").click()
    assert event.value.ok and state()["selected_id"] == first
    with page.expect_download() as download:
        page.get_by_role("link", name="下载封面", exact=True).click()
    assert identify(download.value.path().read_bytes()) == "draft"

    studio.locator("summary").filter(has_text="在此图上修改").click()
    field("修改要求").fill(CHANGE)
    layouts("edits", compare=True)
    result = generate("生成修改版")
    parts, references = model.edits[1]
    assert CHANGE in parts["prompt"] and parts["model"] == IMAGE_MODEL
    assert sorted(references) == ["draft", "genre", "original"]
    assert model.received[1:] == [("/art/v1/images/edits", True)] * 2
    assert result["selected_id"] == first
    generated = [a["id"] for a in result["assets"] if a["kind"] == "generated"]
    assert len(generated) == 2 and first in generated
    (second,) = [key for key in generated if key != first]
    expect(field("查看封面")).to_have_value(second)
    studio.locator("summary").filter(has_text="生成历史").click()
    versions = studio.locator(".versions label")
    expect(versions).to_have_count(2)
    versions.first.click()
    expect(field("查看封面")).to_have_value(first)
    versions.last.click()
    expect(field("查看封面")).to_have_value(second)
    layouts("revised", compare=True)
    with page.expect_download() as download:
        page.get_by_role("link", name="下载封面", exact=True).click()
    assert identify(download.value.path().read_bytes()) == "revised"
    page.reload()
    button("选用与修改").click()
    for key in (first, second):
        field("查看封面").select_option(key)
    saved = state()
    assert saved["selected_id"] == first
    for stage, group, choice in (
        ("summary", "text", TEXT_MODEL),
        ("image", "art", IMAGE_MODEL),
    ):
        profile = saved["settings"][stage]
        assert profile["profile_id"] == ids[group] and profile["model"] == choice
    assert page.request.get(credentials).json() == initial
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(base + "/#/overview")
    shelf_cover = page.locator(".work").filter(has_text=BOOK).locator(".book-cover img")
    expect(shelf_cover).to_be_visible()
    assert (
        identify(page.request.get(shelf_cover.evaluate("el => el.src")).body())
        == "draft"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    shelf_cover.click()
    expect(studio).to_be_visible()
    assert page.url.endswith("/cover")
    button("选用与修改").click()
    field("查看封面").select_option(original)
    with action("select") as event:
        button("设为正式封面").click()
    assert event.value.ok
    expect(
        studio.locator(".cover-pair").get_by_text("正式封面", exact=True)
    ).to_be_visible()
    page.reload()
    expect(studio.locator('img[alt="当前正式封面"]')).to_be_visible()
    assert state()["selected_id"] == original
    page.goto(base + "/#/overview")
    expect(shelf_cover).to_be_visible()
    assert (
        identify(page.request.get(shelf_cover.evaluate("el => el.src")).body())
        == "original"
    )
    expect(page.locator(".work .book-cover")).to_have_count(1)
    if folder := os.getenv("WORKFLOW_SHOTS"):
        page.screenshot(path=str(Path(folder) / "cover-shelf-390.png"), full_page=True)
    assert len(model.received) == 3
    assert not errors, errors
    print(
        "PASS download, revision history and selected cover survive reload without changing global settings"
    )

    # Two source chunks and a synthesis. Fail the second chunk even on format retries.
    for n, char in [(1, "甲"), (2, "乙")]:
        (work / f"{n}_origin.txt").write_text(char * 6000, encoding="utf-8")
    start = len(model.calls)
    model.fail_after = start + 1
    shelf_cover.click()
    expect(studio.get_by_text("预计请求 3 次。", exact=False)).to_be_visible()
    with action("summarize") as event:
        button("生成全书总结").click()
    response = event.value
    assert response.ok and response.request.post_data_json["completed"] == 0
    assert wait_for_job(page, base, response.json()["job"])["state"] == "failed"
    assert len(model.calls) == start + 4
    resume = "继续生成全书总结"
    progress = studio.get_by_text("已自动保存 1/3 步，预计还需请求 2 次。")
    expect(progress).to_be_visible()
    expect(button(resume)).to_be_enabled()
    expect(field("全书总结")).to_have_value(SUMMARY)
    layouts("resume")
    page.reload()
    expect(progress).to_be_visible()
    pick("总结", "text", "default-text")
    expect(studio.get_by_text("预计请求 3 次。", exact=False)).to_be_visible()
    expect(button(resume)).to_have_count(0)
    pick("总结", "global", "translator")
    expect(progress).to_have_count(0)
    pick("总结", "text", TEXT_MODEL)
    expect(progress).to_be_visible()
    model.result = {"summary": "续跑成功", "brief": BRIEF}
    result = generate(resume, summary=True, completed=1)
    assert "从第 2 步继续" in confirmations[-1] and "重试 2 次" in confirmations[-1]
    assert len(model.calls) == start + 6
    assert "乙" * 100 in model.calls[-2]["messages"][1]["content"]
    assert result["plan"]["completed"] == 0
    expect(field("全书总结")).to_have_value("续跑成功")
    expect(button("生成全书总结")).to_be_enabled()
    assert not errors, errors
    print("PASS summary resumes only the matching plan after a failed job and reload")

    # Refresh the saved standby services in place, independently of book edits.
    def refresh_models(prefix, group, choice):
        version = page.request.get(credentials).json()["version"]
        with page.expect_response(credentials + "/refresh") as event:
            button("重新拉取" + prefix + "模型列表").click()
        response = event.value
        assert response.ok
        assert response.request.post_data_json == {"id": ids[group], "version": version}
        assert all(secret not in response.text() for secret in KEYS.values())
        assert response.json()["status"]["active_id"] == ids["global"]
        selector = field(prefix + "模型")
        expect(selector).to_be_enabled()
        expect(selector).to_have_value(choice)
        selector.click()
        expect(
            studio.locator(f'.combo-option[data-value="{group}-new"]')
        ).to_be_visible()
        selector.press("Escape")

    version_before = state()["version"]
    draft = "只在本页编辑，暂不保存。"
    field("全书总结").fill(draft)
    refresh_models("总结", "text", TEXT_MODEL)
    expect(field("全书总结")).to_have_value(draft)
    # The new context limit fits both chapters in one call.
    expect(studio.get_by_text("预计请求 1 次。", exact=False)).to_be_visible()
    button("封面设计").click()
    field("美术描述").fill(draft)
    refresh_models("生图", "art", IMAGE_MODEL)
    expect(field("美术描述")).to_have_value(draft)
    expect(studio.get_by_alt_text("original.png")).to_be_visible()
    expect(studio.get_by_alt_text("genre.png")).to_be_visible()
    button("选用与修改").click()
    field("查看封面").select_option(second)
    studio.locator("summary").filter(has_text="在此图上修改").click()
    field("修改要求").fill(CHANGE)
    refresh_models("生图", "art", IMAGE_MODEL)
    expect(field("查看封面")).to_have_value(second)
    expect(field("修改要求")).to_have_value(CHANGE)

    # On another device's profile change, require an explicit reload of the draft.
    external = page.request.post(
        credentials,
        data={
            "action": "activate_profile",
            "id": ids["global"],
            "model": "translator",
            "version": page.request.get(credentials).json()["version"],
        },
    )
    assert external.ok
    with page.expect_response(credentials + "/refresh") as event:
        button("重新拉取生图模型列表").click()
    assert event.value.status == 409
    expect(button("重新载入")).to_be_visible()
    expect(field("修改要求")).to_have_value(CHANGE)
    assert state()["version"] == version_before
    assert len(model.calls) == start + 6 and len(model.edits) == 2
    assert not errors, errors
    print(
        "PASS refreshing cover models preserves unsaved drafts and recalculates the estimate"
    )

    # Default is a per-browser choice. The server receives a concrete model.
    button("重新载入").click()
    expect(button("重新载入")).to_have_count(0)
    expect(field("生图配置组")).to_have_value(ids["art"])
    field("生图模型").click()
    page.get_by_role("listbox", name="生图模型选项").get_by_role(
        "option", name="默认", exact=True
    ).click()
    button("封面设计").click()
    expect(field("生图配置组")).to_have_value("")
    expect(field("生图模型")).to_have_value("translator")
    expect(field("生图方式")).to_have_value("auto")
    button("整书总结").click()
    expect(field("总结模型")).to_have_value(TEXT_MODEL)
    field("总结配置组").select_option("")
    expect(field("总结模型")).to_have_value("translator")
    with action("save") as event:
        button("保存更改").click()
    assert event.value.ok
    active = {"profile_id": ids["global"], "model": "translator"}
    assert event.value.request.post_data_json["settings"] == {
        "summary": active,
        "image": {**active, "mode": "auto"},
    }

    def activate(group, model_name):
        changed = page.request.post(
            credentials,
            data={
                "action": "activate_profile",
                "id": ids[group],
                "model": model_name,
                "version": page.request.get(credentials).json()["version"],
            },
        )
        assert changed.ok
        page.reload()

    activate("text", TEXT_MODEL)
    expect(field("总结配置组")).to_have_value("")
    expect(field("总结模型")).to_have_value(TEXT_MODEL)
    generate("生成全书总结", summary=True)
    assert model.received[-1] == ("/text/v1/chat/completions", True)
    expect(field("总结配置组")).to_have_value("")
    # Manually pin the very model currently used as default.
    field("总结模型").click()
    page.locator(f'.combo-option[data-value="{TEXT_MODEL}"]').click()
    expect(field("总结配置组")).to_have_value(ids["text"])
    with action("save") as event:
        button("保存更改").click()
    assert event.value.ok
    activate("art", IMAGE_MODEL)
    expect(field("总结配置组")).to_have_value(ids["text"])
    expect(field("总结模型")).to_have_value(TEXT_MODEL)
    button("封面设计").click()
    expect(field("生图配置组")).to_have_value("")
    expect(field("生图模型")).to_have_value(IMAGE_MODEL)
    result = generate("生成封面")
    assert model.received[-1] == ("/art/v1/images/edits", True)
    assert result["settings"]["image"]["model"] == IMAGE_MODEL
    studio.locator("summary").filter(has_text="在此图上修改").click()
    expect(field("生图配置组")).to_have_value("")
    assert not errors, errors
    print(
        "PASS summary and image defaults follow the active model, while explicit pins stay put"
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
