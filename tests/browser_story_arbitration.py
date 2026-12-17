"""Exercise automatic duplicate handling and disputed forms of address on loopback."""

import json
import os
import shutil
import sys
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, profiles
from browser_story_agents import AgentModel
from browser_story_delegation import prompt
from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story

TITLE = "艾薇儿称领主夏尔为“夏尔大人”。"
OTHER = "艾薇儿改称夏尔为“主人”。"
REASON = "这句话可能是在开玩笑，无法确定艾薇儿是否改变了对夏尔的日常称呼。"
SOURCES = {
    50: "艾薇儿似乎猜到了什么：“夏尔大人，你这是要跑路吗？”",
    54: "艾薇儿再次催促：“夏尔大人，请留步！”",
    58: "艾薇儿笑着问夏尔：“以后我该叫你主人吗？”",
}


def seed(work):
    source = "\n".join(SOURCES.get(n, f"街边的第{n}盏灯。") for n in range(1, 59))
    (work / "1_origin.txt").write_text(source, encoding="utf-8")
    drafts = [
        {
            "kind": "relationship",
            "chapter": 1,
            "paragraph": number,
            "quote": line,
            "subject": "艾薇儿",
            "object": "夏尔",
            "topic": "称呼",
            "value": OTHER if number == 58 else TITLE,
        }
        for number, line in SOURCES.items()
    ]
    ids = []
    assert story.add_drafts(work, drafts, inserted_ids=ids) == 3
    story.update(
        work,
        {
            "action": "approve",
            "version": story.book(work)["version"],
            "ids": ids[:1],
        },
    )
    return ids


class ArbitrationModel(AgentModel):
    def do_POST(self):
        if (
            self.path != "/text/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS["text"]
        ):
            return self.send_error(403)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(request)
        drafts = prompt(request["messages"])["drafts"]
        # First pass deliberately approves both claims. NovelKit must link the
        # identical one and ask for a separate decision on the disputed change.
        reviews = [
            {
                "id": draft["id"],
                "decision": "pending" if "question" in draft else "approve",
                "basis": "uncertain" if "question" in draft else "direct",
                "evidence": "quote",
                "reason": REASON if "question" in draft else "原文中出现这一称呼。",
            }
            for draft in drafts
        ]
        self.respond(request, {"content": json.dumps({"reviews": reviews})}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = ArbitrationModel
    work = root / "works" / BOOK
    main, repeated, disputed = seed(work)
    translation = (work / "1_translated.txt").read_bytes()
    api = base + "/api/works/" + quote(BOOK)
    errors = []
    page.set_default_timeout(10_000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def post(name, endpoint="review"):
        with page.expect_response(
            lambda r: r.url == f"{api}/{endpoint}" and r.request.method == "POST"
        ) as response:
            button(name).click()
        result = response.value
        assert result.ok, result.text()
        return result.json()

    def records():
        return {r["id"]: r for r in page.request.get(api + "/story").json()["items"]}

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    _, groups = profiles(page, base + "/api/settings/credentials", model)
    before = records()
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    page.get_by_role("button", name="待审核").click()
    page.locator("summary").filter(has_text="AI 审核").click()
    page.get_by_label("审核模式", exact=True).select_option("full")
    page.get_by_label("审核配置组", exact=True).select_option(groups["text"])
    estimate = post("估算审核用量")["estimate"]
    assert estimate["count"] == 2 and not model.calls
    result = wait_for_job(page, base, post("开始审核 2 条")["job"])
    assert result["state"] == "done", result
    assert len(model.calls) == 2 <= estimate["max_calls"]
    initial, second = (prompt(r["messages"]) for r in model.calls)
    (node,) = initial["nodes"]
    assert node["draft_ids"] == [repeated, disputed]
    (prior,) = node["history"]
    assert prior["active"] and prior["id"] == main and prior["quote"] == SOURCES[50]
    (case,) = second["drafts"]
    assert case["id"] == disputed and case["question"]
    (rival,) = case["arbitration"]
    assert rival["id"] == main and rival["status"] == "approved"
    assert any(
        p["paragraph"] == 50 and p["text"] == SOURCES[50] for p in case["comparison"]
    )
    after = records()
    assert after[main] == before[main]
    assert after[repeated]["target_id"] == main
    assert after[repeated]["status"] == "approved"
    assert after[repeated]["operation"] == "merge"
    assert after[repeated]["quote"] == SOURCES[54]
    assert after[disputed]["status"] == "pending"
    assert REASON in after[disputed]["review"]["reason"]
    print("PASS automatic duplicate merge and targeted second opinion on changed title")

    entries = page.locator("article.entry")
    expect(entries).to_have_count(1, timeout=10_000)
    expect(entries).to_contain_text(REASON)
    expect(entries).to_contain_text(SOURCES[58])
    conflict = entries.locator("details.record-conflict")
    conflict.locator("summary").filter(has_text="查看冲突记录").click()
    expect(
        conflict.get_by_role("button", name="第 1 章 · 原文第 50 段")
    ).to_be_visible()
    for text in (TITLE, SOURCES[50]):
        expect(conflict.get_by_text(text, exact=False).first).to_be_visible()
    for width in (320, 390, 1360):
        page.set_viewport_size({"width": width, "height": 844})
        for box in (page.locator("main"), entries, conflict):
            assert box.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
    print("PASS conflicting records and source passages at phone and desktop widths")

    history = page.locator("details.review-box").filter(has_text="审核记录")
    history.locator("> summary").click()
    expect(history).to_contain_text("合并 1")
    expect(history).to_contain_text("需人工 1")
    button("查看审核理由").click()
    historical = history.locator("details.record-conflict")
    historical.locator("summary").click()
    expect(historical.get_by_text(SOURCES[50])).to_be_visible()
    post("撤销本批", "story")
    restored = records()
    assert restored.keys() == before.keys()
    for key, old in before.items():
        for field in (
            "status",
            "operation",
            "target_id",
            "value",
            "paragraph",
            "quote",
        ):
            assert restored[key][field] == old[field]
        assert "review" not in restored[key]
    assert (work / "1_translated.txt").read_bytes() == translation
    expect(entries).to_have_count(2)
    expect(page.locator("details.record-conflict")).to_have_count(0)
    assert not errors, errors
    print("PASS undo restores the two drafts and leaves the human approval intact")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
