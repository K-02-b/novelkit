"""Approve a draft during linked review, then resume a separate failed batch."""

import json
import os
import shutil
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, profiles
from browser_story_agents import AgentModel
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

NAMES = ["林舟", "阿九", "白雪", "南风", "黑羽", "江流", "赵云", "顾宁", "夏尔"]
FIRST = [f"{name}是灯塔守卫。" for name in NAMES]
SECOND = "夏尔从窗外望向海面。"
THIRD = [f"{name}找到了自己的信物。" for name in NAMES]


class LiveModel(AgentModel):
    def do_POST(self):
        group = self.path.split("/")[1]
        if (
            group not in ("text", "art")
            or self.path != f"/{group}/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS[group]
        ):
            return self.send_error(403)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(body)
        last = body["messages"][-1]
        payload = json.loads(last["content"])
        if group == "text":
            if last["role"] == "tool":
                result = {"facts": []}
            elif payload["1"] == SECOND:
                return self.query(body, "search_memory", {"query": "夏尔"})
            else:
                result = {
                    "facts": [
                        {
                            "kind": "identity" if line in FIRST else "event",
                            "subject": line[:2],
                            "paragraph": int(pos),
                            "quote": line,
                            "value": line[:-1],
                        }
                        for pos, line in payload.items()
                    ]
                }
        else:
            drafts = payload["drafts"]
            last_batch = len(drafts) == 1 and drafts[0]["paragraph"] == 9
            conflict = last_batch and payload["chapter"] == 1
            if conflict:
                # Keep a conflicting AI decision in flight until the UI commits.
                self.server.started.set()
                if not self.server.release.wait(25):
                    return self.send_error(504)
            if last_batch and payload["chapter"] == 3 and self.server.fail_once:
                self.server.fail_once = False
                result = {"reviews": []}
            else:
                result = {
                    "reviews": [
                        {
                            "id": item["id"],
                            "decision": "reject" if conflict else "approve",
                            "basis": "direct",
                            "evidence": "quote",
                            "reason": "无需保留。" if conflict else "引文明确。",
                        }
                        for item in drafts
                    ]
                }
        self.respond(body, {"content": json.dumps(result)}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = LiveModel
    model.release.clear()
    model.fail_once = True
    work = root / "works" / BOOK
    for number, source in enumerate(("", "\n".join(FIRST), SECOND)):
        (work / f"{number}_origin.txt").write_text(source, encoding="utf-8")
    original = (work / "1_translated.txt").read_bytes()
    api = base + "/api/works/" + quote(BOOK)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.set_default_timeout(10_000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def post(control, endpoint="observer"):
        with page.expect_response(
            lambda r: r.url == f"{api}/{endpoint}" and r.request.method == "POST"
        ) as response:
            control.click()
        result = response.value
        assert result.ok, result.text()
        return result.json()

    def state():
        return page.request.get(api + "/story").json()

    def finish(job, expected="done"):
        result = wait_for_job(page, base, job)
        assert result["state"] == expected, result

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    _, groups = profiles(page, base + "/api/settings/credentials", model)
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    mode = page.get_by_label("审核模式", exact=True)
    page.get_by_label("分析配置组", exact=True).select_option(groups["text"])
    mode.select_option("full")
    page.get_by_label("审核配置组", exact=True).select_option(groups["art"])
    plan = post(button("估算用量"))["estimate"]
    assert plan["chapters"] == 2 and not model.calls
    job = post(button("开始分析 2 章"))["job"]
    try:
        page.get_by_role("button", name="审核中心").click()
        assert model.started.wait(12)
        # The queue must update while the worker runs, without a page reload.
        rows = page.locator("article.entry")
        expect(rows).to_have_count(1, timeout=10_000)
        expect(rows).to_contain_text(FIRST[-1])
        before = state()
        assert before["review_batches"][0]["approved"] == 8
        post(rows.get_by_role("button", name="确认使用"), "story")
        expect(rows).to_have_count(0)
    finally:
        model.release.set()
    finish(job)
    after = state()
    assert after["review_batches"] == before["review_batches"]
    assert len(after["items"]) == 9
    assert all(item["status"] == "approved" for item in after["items"])
    human = next(item for item in after["items"] if item["subject"] == "夏尔")
    assert "review" not in human
    assert [(r["actor"], r["action"]) for r in human["revisions"]] == [
        ("human", "approve")
    ]
    assert len(model.calls) == 5
    lookup = model.calls[-1]["messages"][-1]
    assert lookup["role"] == "tool"
    (memory,) = json.loads(lookup["content"])
    assert memory["id"] == human["id"] and memory["status"] == "approved"
    assert memory["current"]
    print("PASS manual approval wins and chapter 2 can retrieve it as confirmed")

    (work / "3_origin.txt").write_text("\n".join(THIRD), encoding="utf-8")
    button("逐章分析").click()
    mode.select_option("full")
    plan = post(button("估算用量"))["estimate"]
    assert plan["chapters"] == 1 and not plan["resume_drafts"]
    finish(post(button("开始分析 1 章"))["job"], "failed")
    interrupted = state()
    assert len(interrupted["items"]) == 18
    (remaining,) = [r for r in interrupted["items"] if r["status"] == "pending"]
    assert remaining["quote"] == THIRD[-1]
    count = len(model.calls)
    plan = post(button("估算用量"))["estimate"]
    assert not plan["calls"] and not plan["chapters"]
    assert plan["resume_chapters"] == plan["resume_drafts"] == plan["resume_calls"] == 1
    assert len(model.calls) == count
    finish(post(button("继续审核 1 条"))["job"])
    assert len(model.calls) == count + 1
    last = model.calls[-1]
    assert last["model"] == "default-art"
    (draft,) = json.loads(last["messages"][-1]["content"])["drafts"]
    assert draft["id"] == remaining["id"]
    complete = state()
    assert {r["id"] for r in complete["items"]} == {
        r["id"] for r in interrupted["items"]
    }
    assert all(r["status"] == "approved" for r in complete["items"])
    assert (work / "1_translated.txt").read_bytes() == original
    assert not errors, errors
    print("PASS resume sends only the unreviewed draft without re-extracting chapters")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
