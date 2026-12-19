"""A later chapter can corroborate a clue without revealing it retroactively."""

import json
import os
import shutil
import sys
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, profiles
from browser_story_agents import AgentModel
from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story

CLUE = "有人猜测夏尔是北港的守塔人。"
PROOF = "夏尔的任命书写得清楚，他正是北港的守塔人。"
FACT = "夏尔是北港的守塔人"


class ClueModel(AgentModel):
    def do_POST(self):
        if (
            self.path != "/text/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS["text"]
        ):
            return self.send_error(403)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = json.loads(body["messages"][-1]["content"])
        self.server.calls.append(prompt)
        (draft,) = prompt["drafts"]
        answer = {"id": draft["id"]}
        if prompt["chapter"] == 1:
            answer.update(
                decision="pending", basis="uncertain", reason="尚无任命证据。"
            )
        else:
            (clue,) = draft["earlier_clues"]
            answer.update(
                decision="approve",
                basis="direct",
                evidence="quote",
                reason="任命书证实了此前的猜测。",
                confirms_id=clue["id"],
            )
        self.respond(body, {"content": json.dumps({"reviews": [answer]})}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = ClueModel
    work = root / "works" / BOOK
    drafts = []
    for number, line in enumerate((CLUE, PROOF), 1):
        (work / f"{number}_origin.txt").write_text(line, encoding="utf-8")
        drafts.append(
            {
                "chapter": number,
                "paragraph": 1,
                "kind": "identity",
                "subject": "夏尔",
                "topic": "北港职位",
                "value": FACT,
                "quote": line,
            }
        )
    assert story.add_drafts(work, drafts) == 2
    api = base + "/api/works/" + quote(BOOK)
    page.set_default_timeout(10_000)
    page.on("dialog", lambda dialog: dialog.accept())
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def submit(name, endpoint="review"):
        with page.expect_response(f"{api}/{endpoint}") as response:
            button(name).click()
        result = response.value
        assert result.ok, result.text()
        data = result.json()
        if "job" in data:
            completed = wait_for_job(page, base, data["job"])
            assert completed["state"] == "done", completed
        return data

    def records():
        items = page.request.get(api + "/story").json()["items"]
        return sorted(items, key=lambda item: item["chapter"])

    def preview(chapter):
        version = page.request.get(api + f"/text/{chapter}").json()["version"]
        result = page.request.post(
            api + f"/memory/{chapter}/preview", data={"chapter_version": version}
        )
        assert result.ok, result.text()
        return [item["value"] for item in result.json()["facts"]]

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    _, groups = profiles(page, base + "/api/settings/credentials", model)
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    button("审核中心").click()
    page.get_by_label("审核模式", exact=True).select_option("smart")
    page.get_by_label("审核配置组", exact=True).select_option(groups["text"])
    page.get_by_label("审核范围", exact=True).select_option("range")
    assert submit("估算审核用量")["estimate"]["count"] == 1
    submit("开始审核 1 条")
    expect(page.locator("article.entry").filter(has_text=CLUE)).to_contain_text(
        "需人工"
    )
    original, later = records()
    assert original["review"]["decision"] == "pending"
    assert not preview(1) and not preview(2)

    page.get_by_label("审核模式", exact=True).select_option("full")
    page.get_by_label("结束章").fill("2")
    page.get_by_label("起始章").fill("2")
    assert submit("估算审核用量")["estimate"]["count"] == 1
    submit("开始审核 1 条")
    expect(page.get_by_text("待审核 · 0", exact=True)).to_be_visible()
    expect(page.locator("article.entry")).to_have_count(0)
    first, second = model.calls
    assert PROOF not in json.dumps(first, ensure_ascii=False)
    assert second["drafts"][0]["earlier_clues"][0]["id"] == original["id"]
    early, proof = records()
    assert early["status"] == "pending" and early["review"] == original["review"]
    assert early["resolved_by"]["id"] == later["id"]
    assert (
        proof["status"] == "approved" and proof["corroborates"]["id"] == original["id"]
    )
    assert not preview(1) and preview(2) == [FACT]
    button("记忆管理").click()
    tree = page.locator(".story-tree")
    tree.locator(".roots > li > button").filter(has_text="夏尔").click()
    tree.locator(".branches > li > button").filter(has_text="身份").click()
    record = tree.locator("article.entry")
    for text in ("前文线索", CLUE, PROOF):
        expect(record).to_contain_text(text)
    print("PASS linked citations are visible and chapter 1 remains spoiler-free")

    button("审核中心").click()
    page.locator("summary").filter(has_text="审核记录").click()
    submit("撤销本批", "story")
    expect(page.get_by_text("待审核 · 2", exact=True)).to_be_visible()
    early, proof = records()
    assert early["id"] == original["id"] and early["review"] == original["review"]
    assert "resolved_by" not in early and "corroborates" not in proof
    assert proof["id"] == later["id"] and proof["status"] == "pending"
    assert not preview(2) and len(model.calls) == 2 and not errors
    print("PASS undoing chapter 2 restores the earlier pending clue and its review")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
