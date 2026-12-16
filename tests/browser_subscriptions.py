"""Exercise subscription profiles in a temporary installation with fake CLIs."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import BRIEF, SUMMARY, identify, png
from browser_webpanel import BOOK, TOKEN, FakeModel, fixture
from playwright.sync_api import expect, sync_playwright

KEY = "loopback-only-ordinary-model-key"
TEXT_MODEL = "gemini-4-hydrogen-high"
IMAGE_MODEL = "gemini-4-hydrogen-low"


def install_cli(home):
    (home / "draft.png").write_bytes(png("draft"))
    (home / "summary.json").write_text(
        json.dumps({"summary": SUMMARY, "brief": BRIEF}), encoding="utf-8"
    )
    cli = home / "agy"
    cli.write_text(
        f"#!{sys.executable}\n"
        + r"""
import json
import os
import sys
import uuid
from pathlib import Path

home = Path(__file__).parent
assert Path.home() == home and not os.environ.get("API_KEY")
args = sys.argv[1:]
assert args[0] == "--settings" and json.loads(args[1])["useG1Credits"] is False
args = args[2:]
if args[0] == "login":
    assert "--status" in args
    print("Logged in")
elif args[0] == "usage":
    buckets = [{"id": k, "remaining_fraction": 1} for k in ("gemini-weekly", "gemini-5h")]
    print(json.dumps({"status": "SUCCESS", "command": {"data": {"groups": [{"buckets": buckets}]}}}))
elif args[0] == "models":
    print("gemini-4-hydrogen-low\ngemini-4-hydrogen-high")
else:
    assert "--disable-slash-commands" in args
    assert all(args[args.index(flag) + 1] == "stream-json" for flag in ("--input-format", "--output-format"))
    chosen = args[args.index("--model") + 1]
    request = json.loads(sys.stdin.readline())
    assert request["event"] == "user"
    prompt = request["message"]["content"]
    cid = str(uuid.uuid4())
    if "ImagePaths=" in prompt:
        refs = json.loads(next(line.split("=", 1)[1] for line in prompt.splitlines() if line.startswith("ImagePaths=")))
        assert len(refs) == 1 and Path(refs[0]).is_file()
        folder = home / ".gemini" / "antigravity-cli" / "brain" / cid
        logs = folder / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        (folder / "novelkit_cover.png").write_bytes((home / "draft.png").read_bytes())
        params = {"ImagePaths": refs, "AspectRatio": "2:3", "ImageName": "novelkit_cover"}
        (logs / "transcript.jsonl").write_text(json.dumps({"tool_calls": [{"name": "generate_image", "args": params}]}))
        response = "Generated cover"
    else:
        response = (home / "summary.json").read_text(encoding="utf-8")
    with (home / "models-used.txt").open("a", encoding="utf-8") as handle:
        print(chosen, file=handle)
    print(json.dumps({"event":"result", "result":{"status":"SUCCESS","conversation_id":cid,"response":response}}))
""",
        encoding="utf-8",
    )
    cli.chmod(0o700)
    return cli


class OrdinaryService(FakeModel):
    def do_GET(self):
        self.server.checks.append(
            (self.path, self.headers.get("Authorization") == "Bearer " + KEY)
        )
        super().do_GET()


@contextmanager
def installation():
    """Only the test panel and its workers inherit the isolated CLI and HOME."""
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        home = Path(folder)
        cli = install_cli(home)
        environment = {"PATH": folder, "HOME": folder, "NOVELKIT_AGY_PATH": str(cli)}
        with patch.dict(os.environ, environment, clear=True):
            root, base, model = stack.enter_context(fixture())
        model.RequestHandlerClass = OrdinaryService
        model.checks = []
        yield home, root, base, model


def run(page, home, root, base, model):
    endpoint = base + "/api/settings/credentials"
    book = quote(BOOK, safe="")
    cover = base + "/api/works/" + book + "/cover"
    page.set_default_timeout(12000)
    expect.set_options(timeout=12000)
    confirmations, errors = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on("dialog", confirm)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def field(name):
        return page.get_by_label(name, exact=True)

    def choose(label, value):
        selector = field(label)
        selector.click()
        selector.fill(value)
        page.locator(f'.combo-option[data-value="{value}"]').click()
        expect(selector).to_have_value(value)

    def checked(response):
        assert KEY not in response.text()
        assert response.ok and response.json()["ok"], response.text()[:240]
        return response.json()

    def submit(name, suffix=""):
        with page.expect_response(
            lambda r: r.url == endpoint + suffix and r.request.method == "POST"
        ) as event:
            button(name).click()
        assert KEY not in page.content()
        assert KEY not in page.evaluate(
            "JSON.stringify([localStorage, sessionStorage])"
        )
        return checked(event.value)

    def layouts():
        for width in (320, 390, 1360):
            page.set_viewport_size({"width": width, "height": 840})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            ), width

    def generate(name, action, selected):
        confirmations.clear()
        with page.expect_response(
            lambda r: (
                r.url == cover
                and r.request.method == "POST"
                and r.request.post_data_json.get("action") == action
            )
        ) as event:
            button(name).click()
        job = wait_for_job(page, base, checked(event.value)["job"])
        assert job["state"] == "done", job
        assert any(
            selected in message and "订阅" in message for message in confirmations
        )
        return checked(page.request.get(cover))

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    state = checked(page.request.get(endpoint))
    ordinary = state["active_id"]
    url = f"http://127.0.0.1:{model.server_port}/ordinary/v1"
    checked(
        page.request.post(
            endpoint,
            data={
                "action": "save_profile",
                "version": state["version"],
                "id": ordinary,
                "name": "日常翻译",
                "protocol": "openai_chat",
                "base_url": url,
                "api_key": KEY,
                "model": "test-model",
                "models": ["test-model"],
                "activate": True,
            },
        )
    )

    page.goto(base + "/#/settings")
    groups = field("配置组")
    expect(groups).to_have_value(ordinary)
    groups.select_option("")
    field("配置组名称").fill("封面订阅")
    field("接口协议").select_option("agy")
    expect(field("API 地址")).not_to_be_visible()
    expect(field("API Key")).not_to_be_visible()
    expect(page.locator(".model-config")).to_contain_text("agy login")
    discovery = submit("刷新模型列表", "/models")
    assert discovery["capabilities"][TEXT_MODEL]["text_output"] is True
    assert discovery["capabilities"][IMAGE_MODEL]["image_output"] is None
    choose("当前模型", TEXT_MODEL)
    layouts()
    active = submit("保存并启用")["status"]
    subscription = active["active_id"]
    assert subscription != ordinary and active["all_set"]
    profile = next(item for item in active["profiles"] if item["id"] == subscription)
    assert profile["protocol"] == "agy" and profile["configured"]
    assert not profile["base_url"] and "api_key" not in profile
    assert profile["model"] == TEXT_MODEL and IMAGE_MODEL in profile["models"]
    assert (
        profile["capabilities"][IMAGE_MODEL] == discovery["capabilities"][IMAGE_MODEL]
    )
    assert not any(
        line.startswith("API_KEY=" + KEY)
        for line in (root / ".env").read_text().splitlines()
    )
    assert not model.checks and not model.calls
    page.reload()
    expect(groups).to_have_value(subscription)
    expect(field("当前模型")).to_have_value(TEXT_MODEL)
    verified = submit("验证连接", "/verify")
    assert TEXT_MODEL in verified["models"] and IMAGE_MODEL in verified["models"]
    assert not model.checks and not model.calls
    print(
        "PASS subscription discovery, save and verification without a provider URL or API key"
    )

    groups.select_option(ordinary)
    current = submit("启用此配置组")["status"]
    assert current["active_id"] == ordinary
    expect(field("当前模型")).to_have_value("test-model")
    expect(page.locator("input[type=password]")).to_have_value("")
    assert current["keys"]["API_BASE_URL"]["value"] == url
    submit("验证连接", "/verify")
    assert model.checks == [("/ordinary/v1/models", True)]
    print("PASS switching back restores the original model and its isolated API key")

    page.goto(base + "/#/work/" + book + "/cover")
    field("总结配置组").select_option(subscription)
    choose("总结模型", TEXT_MODEL)
    result = generate("生成全书总结", "summarize", TEXT_MODEL)
    assert result["summary"] == SUMMARY and result["brief"] == BRIEF
    expect(field("全书总结")).to_have_value(SUMMARY)
    button("封面设计").click()
    field("生图配置组").select_option(subscription)
    choose("生图模型", IMAGE_MODEL)
    expect(field("生图方式")).not_to_be_visible()
    expect(page.locator(".cover-advanced")).not_to_be_visible()
    field("上传同内容原图").set_input_files(
        {"name": "example.png", "mimeType": "image/png", "buffer": png("original")}
    )
    expect(button("删除参考图 example.png")).to_be_visible()
    extras = ["genre", "draft", "revised"]
    field("上传同品类封面").set_input_files(
        [
            {"name": name + ".png", "mimeType": "image/png", "buffer": png(name)}
            for name in extras
        ]
    )
    expect(button("删除参考图 revised.png")).to_be_enabled()
    expect(button("生成封面")).to_be_disabled()
    expect(page.locator(".cover-studio")).to_contain_text("最多 3 张")
    layouts()
    for extra in extras:
        remove = button("删除参考图 " + extra + ".png")
        remove.click()
        expect(remove).not_to_be_visible()
    expect(button("生成封面")).to_be_enabled()
    result = generate("生成封面", "generate", IMAGE_MODEL)
    (candidate,) = [item for item in result["assets"] if item["kind"] == "generated"]
    expect(field("查看封面")).to_have_value(candidate["id"])
    assert identify(page.request.get(base + candidate["url"]).body()) == "draft"
    assert result["settings"]["image"]["profile_id"] == subscription
    assert result["settings"]["summary"]["profile_id"] == subscription
    assert checked(page.request.get(endpoint)) == current
    assert model.checks == [("/ordinary/v1/models", True)] and not model.calls
    assert (home / "models-used.txt").read_text().splitlines() == [
        TEXT_MODEL,
        IMAGE_MODEL,
    ]
    assert not errors, errors
    print(
        "PASS offline subscription summary and reference-based cover preserve the ordinary active profile"
    )


if __name__ == "__main__":
    with installation() as install, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(), *install)
        finally:
            browser.close()
