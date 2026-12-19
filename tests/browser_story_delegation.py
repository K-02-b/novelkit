"""Compare smart and full review on the same drafts using a loopback model."""

import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, profiles
from browser_story_agents import AgentModel, digest
from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story

INTRO = "“神谕”游戏发售当晚，夏尔一觉醒来，发现自己成了游戏中的“新手村boss”。"
ROLE = "夏尔在“神谕”发售之夜成为新手村首领"
GAME = "“神谕”是一款游戏。"
ASSIGNMENT = "夏尔接过印信，从此成为北港领主。"
NEXT_ROLE = "夏尔成为北港领主"
WITNESS = "印信上刻着北港的徽记。"
GEM = "阿九拾起一块红色宝石。"
WRONG = "阿九拾起一块蓝色宝石"
CORRECT = "阿九拾起一块红色宝石"
REASON = "引文明确写了红色。"


def seed(work):
    chapters = [
        "\n".join([f"序言{n}。" for n in range(1, 9)] + [INTRO]),
        f"{ASSIGNMENT}\n{WITNESS}\n{GEM}",
    ]
    for n, text in enumerate(chapters):
        (work / f"{n}_origin.txt").write_text(text, encoding="utf-8")
    checkpoint = json.dumps({str(n): digest(t) for n, t in enumerate(chapters)})
    (work / ".observer.json").write_text(checkpoint, encoding="utf-8")

    def draft(chapter, paragraph, subject, kind, value):
        return {
            "chapter": chapter,
            "paragraph": paragraph,
            "subject": subject,
            "kind": kind,
            "quote": chapters[chapter].splitlines()[paragraph - 1],
            "value": value,
        }

    drafts = [
        draft(0, 9, "夏尔", "identity", ROLE),
        draft(0, 9, "神谕", "setting", GAME),
        draft(1, 1, "夏尔", "identity", NEXT_ROLE),
        draft(1, 3, "阿九", "event", WRONG),
    ]
    assert story.add_drafts(work, drafts) == len(drafts)
    return checkpoint


def prompt(messages):
    return next(
        json.loads(m["content"])
        for m in messages
        if m["role"] == "user" and m["content"].startswith("{")
    )


class ReviewModel(AgentModel):
    def do_POST(self):
        if (
            self.path != "/text/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS["text"]
        ):
            return self.send_error(403)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(request)
        messages = request["messages"]
        payload = prompt(messages)
        drafts = payload["drafts"]
        if (
            payload["mode"] == "full"
            and len(drafts) > 1
            and messages[-1]["role"] == "user"
        ):
            return self.query(request, "get_context", {"id": drafts[0]["id"]})
        reviews = []
        for draft in drafts:
            answer = {"id": draft["id"], "basis": "direct", "evidence": draft["quote"]}
            if payload["chapter"] == 0:
                answer.update(
                    decision="approve", reason="引号标识游戏名称和称号，叙述明确。"
                )
            elif payload["mode"] == "smart" or (
                draft["subject"] == "阿九" and "question" not in draft
            ):
                answer.update(
                    decision="pending", basis="uncertain", reason="需要修订或更新。"
                )
            elif draft["subject"] == "阿九":
                answer.update(decision="correct", value=CORRECT, reason=REASON)
            else:
                answer.update(
                    decision="update",
                    basis="verified",
                    target_id=draft["related"][0]["id"],
                    reason="领主印信证明身份变化。",
                )
            reviews.append(answer)
        self.respond(request, {"content": json.dumps({"reviews": reviews})}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = ReviewModel
    work = root / "works" / BOOK
    checkpoint = seed(work)
    api = base + "/api/works/" + quote(BOOK)
    errors, prompts = [], []
    page.set_default_timeout(10_000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        prompts.append(dialog.message)
        dialog.accept()

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def submit(name, endpoint="review"):
        with page.expect_response(f"{api}/{endpoint}") as response:
            button(name).click()
        result = response.value
        assert result.ok, result.text()
        body = result.json()
        if "job" in body:
            finished = wait_for_job(page, base, body["job"])
            assert finished["state"] == "done", finished
        return body

    def records():
        return {r["value"]: r for r in page.request.get(api + "/story").json()["items"]}

    page.on("dialog", confirm)
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    _, groups = profiles(page, base + "/api/settings/credentials", model)
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    page.get_by_role("button", name="审核中心").click()
    page.get_by_label("审核模式", exact=True).select_option("smart")
    page.get_by_role("button", name="全选全部待审").click()
    mode = page.get_by_label("审核模式", exact=True)
    expect(mode).to_have_value("smart")
    page.get_by_label("审核配置组", exact=True).select_option(groups["text"])
    plan = submit("估算审核用量")["estimate"]
    assert plan["count"] == 4 and plan["calls"] == 2 and not model.calls
    submit("开始审核 4 条")
    smart = records()
    assert all(smart[v]["status"] == "approved" for v in [ROLE, GAME]), smart
    assert all(smart[v]["review"]["decision"] == "pending" for v in [NEXT_ROLE, WRONG])
    page.locator("summary").filter(has_text="审核记录").click()
    history = page.locator("details.review-box").filter(has_text="审核记录")
    expect(history).to_contain_text("自动处理率 50%")
    print("PASS smart review accepts quoted names and paraphrases in the introduction")

    mode.select_option("full")
    before = len(model.calls)
    button("全选全部待审").click()
    plan = submit("估算审核用量")["estimate"]
    assert plan["count"] == 2 and len(model.calls) == before
    submit("开始审核 2 条")
    assert "全自动审核" in prompts[-1]
    assert len(model.calls) == before + 3
    assert "get_context" in {
        t["function"]["name"] for t in model.calls[before]["tools"]
    }
    lookup = model.calls[before + 1]["messages"][-1]
    # The automatic second pass must include just the unresolved color claim.
    followup = prompt(model.calls[-1]["messages"])["drafts"]
    assert [d["value"] for d in followup] == [WRONG]
    assert followup[0]["window"]["before"] == WITNESS
    assert lookup["role"] == "tool" and WITNESS in lookup["content"]
    full = records()
    assert full[CORRECT]["id"] == smart[WRONG]["id"]
    assert full[CORRECT]["status"] == "approved" and WRONG not in full
    assert full[NEXT_ROLE]["status"] == "approved"
    assert full[NEXT_ROLE]["target_id"] == smart[ROLE]["id"]
    assert full[ROLE]["status"] == "approved"
    expect(history).to_contain_text("自动处理率 100%")
    expect(history).to_contain_text("更新 1")
    expect(history).to_contain_text("修正 1")
    button("查看审核理由").click()
    expect(history).to_contain_text(REASON)
    expect(history).to_contain_text("修改前 · " + WRONG)
    expect(history).to_contain_text(CORRECT)
    for width in (320, 390, 1360):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.locator("main").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1"
        )
        if (shots := os.getenv("WORKFLOW_SHOTS")) and width != 1360:
            history.screenshot(path=Path(shots) / f"delegated-review-{width}.png")
    print("PASS full review uses context, corrects a draft and links a new version")

    submit("撤销本批", "story")
    restored = records()
    assert restored.keys() == smart.keys()
    for value, initial in smart.items():
        for field in ("id", "status", "target_id", "operation", "review"):
            assert restored[value][field] == initial[field]
    assert (work / ".observer.json").read_text(encoding="utf-8") == checkpoint
    assert not errors, errors
    print(
        "PASS undo restores the original draft IDs, decisions, reasons and chapter progress"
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
