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
from browser_cover import BRIEF, CHANGE, SUMMARY, identify, png
from browser_webpanel import BOOK, TOKEN, FakeModel, fixture
from playwright.sync_api import expect, sync_playwright
from test_codex_subscription import _SERVER
from test_codex_subscription import MODEL as CODEX_MODEL

from novelkit import cover_store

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
    if (home / "new-model").is_file():
        print("gemini-refresh-test")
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


def install_codex(home):
    # Reuse the app-server protocol fixture, including its no-API-keys assertions.
    cli = home / "codex"
    cli.write_text(
        f"#!{sys.executable}\nimport sys\nsys.argv.insert(1, 'cover')\n" + _SERVER,
        encoding="utf-8",
    )
    cli.chmod(0o700)
    (home / ".codex").mkdir()
    (home / "fixture.png").write_bytes(png("revised"))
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
        environment = {
            "PATH": folder,
            "HOME": folder,
            "NOVELKIT_AGY_PATH": str(cli),
            "NOVELKIT_CODEX_PATH": str(install_codex(home)),
            "CODEX_HOME": str(home / ".codex"),
        }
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
        assert (
            KEY not in response.text() and "private@example.test" not in response.text()
        )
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
    standby = submit("仅保存配置组")["status"]
    assert standby["active_id"] == ordinary
    expect(field("当前模型")).to_have_value(TEXT_MODEL)
    active = submit("启用此配置组")["status"]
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
    (home / "new-model").touch()
    refreshed = submit("重新拉取模型列表", "/refresh")
    assert refreshed["added"] == 1 and refreshed["changed"]
    assert refreshed["status"]["active_id"] == subscription
    assert checked(page.request.get(endpoint)) == refreshed["status"]
    expect(field("当前模型")).to_have_value(TEXT_MODEL)
    field("当前模型").click()
    expect(page.locator('[data-value="gemini-refresh-test"]')).to_be_visible()
    field("当前模型").press("Escape")
    assert not (home / "models-used.txt").exists()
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

    # The image workflow uses the same book and its saved agy summary.
    page.goto(base + "/#/settings")
    expect(groups).to_have_value(ordinary)
    groups.select_option("")
    field("配置组名称").fill("Codex 订阅")
    field("接口协议").select_option("codex")
    expect(field("API 地址")).not_to_be_visible()
    expect(field("API Key")).not_to_be_visible()
    catalog = submit("刷新模型列表", "/models")
    assert catalog["capabilities"][CODEX_MODEL]["image_input"] is True
    assert catalog["capabilities"]["text-only"]["image_input"] is False
    choose("当前模型", CODEX_MODEL)
    layouts()
    standby = submit("仅保存配置组")["status"]
    assert standby["active_id"] == ordinary
    expect(field("当前模型")).to_have_value(CODEX_MODEL)
    status = submit("启用此配置组")["status"]
    codex = status["active_id"]
    assert len({ordinary, subscription, codex}) == 3
    page.reload()
    expect(groups).to_have_value(codex)
    expect(field("当前模型")).to_have_value(CODEX_MODEL)
    assert submit("验证连接", "/verify")["models"] == catalog["models"]
    request_log = home / "requests"
    previous = len(request_log.read_text().splitlines())
    refreshed = submit("重新拉取模型列表", "/refresh")
    assert not refreshed["changed"] and refreshed["status"] == status
    methods = [
        json.loads(line)["method"]
        for line in request_log.read_text().splitlines()[previous:]
    ]
    assert methods.count("model/list") == 2 and "thread/start" not in methods
    expect(groups).to_have_value(codex)
    expect(field("当前模型")).to_have_value(CODEX_MODEL)
    for group, expected in (
        (subscription, TEXT_MODEL),
        (codex, CODEX_MODEL),
        (ordinary, "test-model"),
    ):
        groups.select_option(group)
        status = submit("启用此配置组")["status"]
        assert status["active_id"] == group
        expect(field("当前模型")).to_have_value(expected)
        if group != ordinary:
            assert not status["keys"]["API_KEY"]["configured"]
    assert status["keys"]["API_BASE_URL"]["value"] == url
    assert status["profiles"] == current["profiles"] + [
        next(row for row in status["profiles"] if row["id"] == codex)
    ]
    submit("验证连接", "/verify")
    assert model.checks == [("/ordinary/v1/models", True)] * 2
    assert "turn/start" not in (home / "requests").read_text()
    print(
        "PASS Codex model discovery, validation and switching among three isolated profiles"
    )

    page.goto(base + "/#/work/" + book + "/cover")
    expect(field("全书总结")).to_have_value(SUMMARY)
    button("封面设计").click()
    field("生图配置组").select_option(codex)
    choose("生图模型", "text-only")
    expect(button("生成封面")).to_be_disabled()
    choose("生图模型", CODEX_MODEL)
    expect(field("生图方式")).not_to_be_visible()
    extras = ["genre", "revised", "draft", "genre", "original"]
    field("上传同品类封面").set_input_files(
        [
            {"name": f"extra-{i}.png", "mimeType": "image/png", "buffer": png(name)}
            for i, name in enumerate(extras)
        ]
    )
    expect(button("删除参考图 extra-4.png")).to_be_enabled()
    # Fold the agy base, content original and five style references into one edit.
    for i, color in enumerate(["draft", "original", *extras]):
        reference = cover_store.inspect_image(png(color), outbound=True)[3]
        (home / f"expected-{i}").write_bytes(reference)
    button("选用与修改").click()
    field("查看封面").select_option(candidate["id"])
    page.locator(".cover-studio summary").filter(has_text="在此图上修改").click()
    expect(field("生图模型")).to_have_value(CODEX_MODEL)
    field("修改要求").fill(CHANGE)
    layouts()
    updated = generate("生成修改版", "generate", CODEX_MODEL)
    assert updated["settings"]["summary"]["profile_id"] == subscription
    assert updated["settings"]["image"]["profile_id"] == codex
    assert updated["summary"] == SUMMARY
    first, second = [item for item in updated["assets"] if item["kind"] == "generated"]
    assert first == candidate and second["source_id"] == first["id"]
    expect(field("查看封面")).to_have_value(second["id"])
    assert identify(page.request.get(base + second["url"]).body()) == "revised"
    requests = [
        json.loads(line) for line in (home / "requests").read_text().splitlines()
    ]
    (turn,) = [r["params"] for r in requests if r.get("method") == "turn/start"]
    assert len(turn["input"]) == 8
    assert all(value in turn["input"][0]["text"] for value in (SUMMARY, BRIEF, CHANGE))
    assert checked(page.request.get(endpoint)) == status
    assert not model.calls and not errors, errors
    print(
        "PASS Codex revises an agy cover with seven ordered inputs and preserves the previous version"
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
