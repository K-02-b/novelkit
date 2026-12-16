"""Recheck a legacy chapter by topic after a reader confirms an earlier fact."""

import json
import os
import re
import shutil
import sys
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, profiles
from browser_story_agents import AgentModel, digest
from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story

ORIGIN = "夏尔与魔女签订了契约。"
RELATED = "夏尔依据魔女契约取得了领地的继承权。"
UNRELATED = "夏尔走进茶馆。"
PROPOSAL = "夏尔取得了领地的继承权"


class RecheckModel(AgentModel):
    def do_POST(self):
        if (
            self.path != "/text/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS["text"]
        ):
            return self.send_error(403)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(body)
        fact = {
            "kind": "event",
            "subject": "夏尔",
            "topic": "领地继承",
            "value": PROPOSAL,
            "paragraph": 1,
            "quote": RELATED,
        }
        self.respond(body, {"content": json.dumps({"facts": [fact]})}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = RecheckModel
    work = root / "works" / BOOK
    chapters = (ORIGIN, RELATED, UNRELATED)
    (work / "0_origin.txt").write_text("", encoding="utf-8")
    for n, source in enumerate(chapters, 1):
        (work / f"{n}_origin.txt").write_text(source, encoding="utf-8")
    translated = work / "2_translated.txt"
    old_text = b"Xia'er inherited the land.\r\n"
    translated.write_bytes(old_text)
    checkpoint = json.dumps({str(n): digest(t) for n, t in enumerate(chapters, 1)})
    progress = work / ".observer.json"
    progress.write_text(checkpoint, encoding="utf-8")
    draft = {
        "kind": "event",
        "chapter": 1,
        "paragraph": 1,
        "subject": "夏尔",
        "topic": "魔女契约",
        "value": ORIGIN[:-1],
        "quote": ORIGIN,
    }
    assert story.add_drafts(work, [draft]) == 1
    api = base + "/api/works/" + quote(BOOK)
    page.set_default_timeout(10_000)
    page.on("dialog", lambda dialog: dialog.accept())
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def submit(control, endpoint="observer"):
        with page.expect_response(
            lambda r: r.url == f"{api}/{endpoint}" and r.request.method == "POST"
        ) as response:
            control.click()
        result = response.value
        assert result.ok, result.text()
        return result.json()

    def estimate():
        control = page.get_by_role("button", name=re.compile("^(估算用量|重新估算)$"))
        plan = submit(control)["estimate"]
        assert plan["chapters"] == plan["calls"] == 0 and plan["skipped"] == 3
        return plan["recheck"]

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    _, groups = profiles(page, base + "/api/settings/credentials", model)
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    button("待审核 · 1").click()
    (confirmed,) = submit(button("确认使用"), "story")["items"]
    assert confirmed["status"] == "approved"
    button("逐章分析").click()
    page.get_by_label("分析配置组", exact=True).select_option(groups["text"])
    expect(page.get_by_label("审核模式", exact=True)).to_have_value("manual")
    plan = estimate()
    assert plan["pending"] == 1 and plan["chapters"] == [2] and plan["budget"] == 0
    expect(button("开始增量复核")).not_to_be_visible()
    page.get_by_label("复核受影响章节").check()
    page.get_by_label("复核请求上限").fill("1")
    plan = estimate()
    assert plan["budget"] == 1 and not model.calls
    job = submit(button("开始增量复核"))["job"]
    result = wait_for_job(page, base, job)
    assert result["state"] == "done", result
    (request,) = model.calls
    assert request["model"] == "default-text"
    assert UNRELATED not in json.dumps(request, ensure_ascii=False)
    prompt = json.loads(request["messages"][-1]["content"])
    assert prompt["chapter"] == 2 and prompt["passages"] == {"1": RELATED}
    assert ORIGIN[:-1] in json.dumps(prompt["previous"], ensure_ascii=False)
    assert not prompt["existing"]
    print("PASS only the chapter sharing the confirmed topic uses the one-call budget")

    finished = estimate()
    assert finished["pending"] == 0 and len(model.calls) == 1
    button("待审核 · 1").click()
    expect(page.locator("article.entry")).to_contain_text(PROPOSAL)
    items = page.request.get(api + "/story").json()["items"]
    original, proposed = sorted(items, key=lambda item: item["chapter"])
    assert original == confirmed
    assert proposed["status"] == "pending" and proposed["chapter"] == 2
    assert "review" not in proposed and proposed["quote"] == RELATED
    assert progress.read_text(encoding="utf-8") == checkpoint
    assert translated.read_bytes() == old_text and not errors
    print(
        "PASS recheck clears the queue, preserves legacy data and adds just one draft"
    )


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
