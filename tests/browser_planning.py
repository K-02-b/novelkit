"""Run character planning, manual review and translation with loopback models."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, TEXT_MODEL, profiles
from browser_story_agents import OLD_ROLE, AgentModel, legacy_book
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

# The explicit definition makes this future spoiler a real RAG hit in chapter 2.
PROOF = "港口领主是指掌管全港的卫士，夏尔生来就由三缕游魂轮流掌控。"
TRUTH = "三缕游魂轮流掌控同一具身体"
EARLY = "保留异常的语气切换。"
LATE = "根据当前掌控身体的游魂区分语气。"
CUSTOM = "照录角色突兀的人称变化，不要主动纠正。"
ATTR = "潮汐轮转中的意识交接"
VOICE = "每次回答之前总要清嗓子。"


def character():
    return {
        "entity": "夏尔",
        "aliases": [],
        "attribute": "意识轮换",
        "truth": TRUTH,
        "established_from": 1,
        "revealed_at": 120,
        "reason": "保留三缕游魂各自的习惯。",
        "rules": [
            {"start": 1, "end": 119, "instruction": EARLY},
            {"start": 120, "end": None, "instruction": LATE},
        ],
        "evidence": [{"chapter": 120, "paragraph": 1, "quote": PROOF}],
    }


class PlanningModel(AgentModel):
    """Require the matching group's key, including for the normal translator."""

    def do_POST(self):
        group = self.path.split("/")[1]
        if (
            group not in KEYS
            or self.path != f"/{group}/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS[group]
        ):
            return self.send_error(403)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(body)
        if group == "global":
            result = {"translated_content": [self.server.translation]}
        else:
            result = self.proposal(body)
            if result is None:
                return
        self.respond(body, {"content": json.dumps(result)}, "stop")

    def proposal(self, body):
        if body["messages"][-1]["role"] == "user":
            return self.query(body, "get_context", {"id": "120:1"})
        return {"plans": [character()]}


class Planner:
    """Shared live panel controls. Each test runs in an isolated temporary workspace."""

    def __init__(self, page, root, base, model):
        self.page, self.base, self.model = page, base, model
        self.work = root / "works" / BOOK
        self.api = base + "/api/works/" + quote(BOOK)
        self.creds = base + "/api/settings/credentials"
        self.confirmations, self.errors = [], []
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))

        def consent(dialog):
            self.confirmations.append(dialog.message)
            dialog.accept()

        page.on("dialog", consent)
        page.set_default_timeout(10_000)
        expect.set_options(timeout=10_000)

    def button(self, title):
        return self.page.get_by_role("button", name=title, exact=True)

    def field(self, label):
        return self.page.get_by_label(label, exact=True)

    def open(self):
        self.page.goto(self.base)
        self.page.locator("input[name=token]").fill(TOKEN)
        self.button("进入面板").click()
        card = self.page.locator(".work").filter(has_text=BOOK)
        expect(card).to_be_visible()
        self.credentials, self.groups = profiles(self.page, self.creds, self.model)
        card.get_by_role("button", name="作品管理").click()
        self.page.get_by_role("link", name="翻译规划", exact=True).click()

    def choose(self, label, group, model):
        self.field(label + "配置组").select_option(self.groups[group])
        selector = self.field(label + "模型")
        selector.click()
        self.page.locator(f'.combo-option[data-value="{model}"]').click()
        expect(selector).to_have_value(model)

    def job(self, data):
        result = wait_for_job(self.page, self.base, data["job"])
        assert result["state"] == "done", result
        assert "fixture-only-" not in json.dumps(result)

    def post(self, button):
        with self.page.expect_response(
            lambda r: r.url == self.api + "/planning" and r.request.method == "POST"
        ) as response:
            button.click()
        result = response.value
        assert result.ok, result.text()
        data = result.json()
        if "job" in data:
            self.job(data)
        return data

    def records(self):
        return self.page.request.get(self.api + "/planning").json()["items"]

    def version(self, chapter):
        return self.page.request.get(self.api + f"/text/{chapter}").json()["version"]

    def preview(self, chapter):
        response = self.page.request.post(
            self.api + f"/memory/{chapter}/preview",
            data={"chapter_version": self.version(chapter), "scope": "all"},
        )
        assert response.ok, response.text()
        return response.json()

    def translate(self, chapter, translation):
        self.model.translation = translation
        count = len(self.model.calls)
        response = self.page.request.post(
            self.api + "/translate",
            data={
                "chapter": chapter,
                "version": self.version(chapter),
                "rag": True,
                "rag_scope": "all",
                "rag_ask": False,
            },
        )
        assert response.ok, response.text()
        self.job(response.json())
        (call,) = self.model.calls[count:]
        assert call["model"] == "default-global"
        return json.dumps(call["messages"], ensure_ascii=False)

    def layout(self, name):
        for width in (320, 1360, 390):
            self.page.set_viewport_size({"width": width, "height": 844})
            assert self.page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            ), (name, width)
            assert self.page.locator("main").evaluate(
                "el => el.scrollWidth <= el.clientWidth + 1"
            ), (name, width)
        if folder := os.getenv("WORKFLOW_SHOTS"):
            self.page.evaluate("window.scrollTo({top:0, behavior: 'instant'})")
            self.page.screenshot(path=Path(folder) / f"{name}.png", full_page=True)

    def check(self):
        assert self.page.request.get(self.creds).json() == self.credentials
        stored = self.page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        assert not any(key in stored for key in KEYS.values())
        assert not self.errors, self.errors


def run(page, root, base, model):
    model.RequestHandlerClass = PlanningModel
    ui = Planner(page, root, base, model)
    work = ui.work
    legacy_book(work)
    (work / "120_origin.txt").write_text(PROOF, encoding="utf-8")
    (work / "glossary.json").write_text(
        json.dumps({"fixed_terms": {"夏尔": "Charles"}})
    )
    card = {
        "id": "a" * 32,
        "kind": "character",
        "name": "夏尔",
        "chapter": 1,
        "aliases": [],
        "facts": "",
        "voice": VOICE,
        "pronouns": "",
    }
    (work / "memory.json").write_text(json.dumps({"cards": [card], "examples": []}))
    before = {path: path.read_bytes() for path in work.iterdir() if path.is_file()}
    ui.open()
    assert PROOF in ui.preview(2)["rendered"]
    ui.choose("人物分析", "text", TEXT_MODEL)
    ui.field("指定人物").fill("夏尔")
    ui.post(ui.button("估算用量"))
    assert not model.calls
    ui.layout("planning-estimate")
    ui.post(ui.button("开始人物全局分析"))
    assert TEXT_MODEL in ui.confirmations[-1]
    first, second = model.calls
    assert first["model"] == second["model"] == TEXT_MODEL
    assert "get_context" in {tool["function"]["name"] for tool in first["tools"]}
    (target,) = json.loads(first["messages"][-1]["content"])["targets"]
    assert target["entity"] == "夏尔"
    assert OLD_ROLE in json.dumps(target["memories"], ensure_ascii=False)
    assert VOICE in json.dumps(target["cards"], ensure_ascii=False)
    proof = second["messages"][-1]
    assert proof["role"] == "tool" and PROOF in proof["content"]
    print("PASS standby character model uses legacy memory, cards and later evidence")

    record = page.locator("article.entry").filter(has_text=TRUTH)
    expect(record).to_be_visible()
    assert not ui.preview(2)["planning"]
    record.locator("summary").filter(has_text="原文依据").click()
    expect(record).to_contain_text(PROOF)
    ui.layout("planning-evidence")
    record.get_by_role("button", name="编辑").click()
    ui.field("属性名").fill(ATTR)
    ui.field("翻译指令").first.fill(CUSTOM)
    ui.layout("planning-editor")
    ui.post(ui.button("保存为待审核"))
    expect(record).to_contain_text(ATTR)
    assert not ui.preview(2)["planning"]
    ui.post(record.get_by_role("button", name="确认使用"))
    (row,) = ui.records()
    assert row["status"] == "approved" and row["attribute"] == ATTR
    assert row["rules"][0]["instruction"] == CUSTOM
    assert all(path.read_bytes() == original for path, original in before.items())
    print("PASS editable open attributes, evidence review and unchanged legacy files")

    ui.button("逐章分析").click()
    expect(ui.field("分析配置组")).to_have_value("")
    expect(ui.field("分析模型")).to_have_value("default-global")
    ui.button("任务通知").click()
    page.get_by_role("link", name="查看翻译规划").click()
    expect(ui.field("人物分析模型")).to_have_value(TEXT_MODEL)
    page.reload()
    expect(ui.field("人物分析配置组")).to_have_value(ui.groups["text"])
    expect(ui.field("人物分析模型")).to_have_value(TEXT_MODEL)
    ui.field("规划状态").select_option("approved")
    expect(record).to_contain_text(ATTR)
    ui.layout("planning-approved")
    early = ui.preview(2)
    assert early["planning"][0]["instruction"] == CUSTOM
    assert "三缕游魂" not in json.dumps(early, ensure_ascii=False)
    assert ui.preview(120)["planning"][0]["instruction"] == LATE
    prompt = ui.translate(2, "Charles became lord of the harbor.")
    assert CUSTOM in prompt and "Charles" in prompt
    for hidden in (ATTR, EARLY, LATE, "三缕游魂"):
        assert hidden not in prompt
    ui.check()
    print("PASS early translation sees only the approved instruction and no spoiler")

    (work / "120_origin.txt").write_text("夏尔的往事无人知晓。", encoding="utf-8")
    assert not ui.preview(2)["planning"]
    print("PASS a changed source paragraph deactivates the plan")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
