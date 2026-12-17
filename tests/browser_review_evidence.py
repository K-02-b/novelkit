"""Retry a legacy review against a multi-line player panel using a local model."""

import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, profiles
from browser_story_agents import AgentModel, legacy_book
from browser_story_delegation import prompt
from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story

NAME = "【玩家id——沈心】"
JOB = "【职业：圣剑士】"
WRONG = "沈心是已完成转职的圣剑士玩家。"
FIXED = "沈心的职业是圣剑士。"
OLD_REASON = "等级不足以证明已转职，缺少职业证据。"
REASON = "同一面板列出职业，未说明如何获得职业。"
FUTURE = "银色徽记中藏着下一关的钥匙。"
PAST = "沈心首次进入地下城。"


def seed(work):
    existing, checkpoint = legacy_book(work)
    lines = [f"路标{n}。" for n in range(1, 53)]
    lines += [NAME, "【等级：39】", JOB, "…", "【玩家id——桦木皮】", "【职业：猎人】"]
    for n, raw in [(35, PAST), (36, "\n".join(lines)), (38, FUTURE)]:
        (work / f"{n}_origin.txt").write_text(raw, encoding="utf-8")
    ids = []
    story.add_drafts(
        work,
        [
            {
                "kind": "identity",
                "subject": "沈心",
                "topic": "职业",
                "value": WRONG,
                "chapter": 36,
                "paragraph": 53,
                "quote": NAME,
            }
        ],
        inserted_ids=ids,
    )
    # A pre-upgrade review has no tool log or supplementary evidence.
    with closing(sqlite3.connect(work / "story.sqlite3")) as db, db:
        db.executescript("""
            CREATE TABLE review_batches(
                id TEXT PRIMARY KEY, model TEXT, mode TEXT, at TEXT, undone INTEGER DEFAULT 0);
            CREATE TABLE review_decisions(
                seq INTEGER PRIMARY KEY, batch_id TEXT, fact_id TEXT, decision TEXT, reason TEXT,
                fingerprint TEXT, old_payload TEXT, old_fingerprint TEXT, UNIQUE(batch_id,fact_id));
            INSERT INTO review_batches VALUES ('legacy','previous-model','full','2026-01-01T00:00:00',0);
        """)
        db.execute(
            """INSERT INTO review_decisions(batch_id,fact_id,decision,reason,fingerprint)
               SELECT 'legacy',id,'pending',?,fingerprint FROM facts WHERE id=?""",
            (OLD_REASON, ids[0]),
        )
    return ids[0], set(existing.values()), checkpoint


class EvidenceModel(AgentModel):
    def do_POST(self):
        if (
            self.path != "/text/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS["text"]
        ):
            return self.send_error(403)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(request)
        messages = request["messages"]
        (draft,) = prompt(messages)["drafts"]
        result = {"id": draft["id"]}
        if len(self.server.calls) == 1:
            return self.query(
                request, "search_source", {"query": "银色徽记", "scope": "future"}
            )
        elif messages[-1].get("tool_call_id") == "call_search_source":
            result.update(decision="pending", basis="uncertain", reason=OLD_REASON)
        elif messages[-1]["role"] == "user":
            return self.query(request, "read_passage", {"chapter": 35, "paragraph": 1})
        elif messages[-1].get("tool_call_id") == "call_read_passage":
            return self.query(request, "search_rag", {"query": "沈心", "scope": "past"})
        else:
            result.update(
                decision="correct",
                basis="verified",
                evidence="quote",
                reason=REASON,
                value=FIXED,
                citations=[{"chapter": 36, "paragraph": 55, "quote": JOB}],
            )
        self.respond(request, {"content": json.dumps({"reviews": [result]})}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = EvidenceModel
    work = root / "works" / BOOK
    key, legacy, checkpoint = seed(work)
    api = base + "/api/works/" + quote(BOOK)
    errors, prompts = [], []
    page.set_default_timeout(10000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        prompts.append(dialog.message)
        dialog.accept()

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def submit(name):
        with page.expect_response(api + "/review") as response:
            button(name).click()
        result = response.value
        assert result.ok, result.text()
        return result.json()

    def records():
        rows = page.request.get(api + "/story").json()["items"]
        return {r["id"]: r for r in rows}

    def layouts(name, section):
        for width in (1360, 320, 390):
            page.set_viewport_size({"width": width, "height": 844})
            for box in (page.locator("main"), section):
                assert box.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), (
                    name,
                    width,
                )
        if shots := os.getenv("WORKFLOW_SHOTS"):
            section.screenshot(path=Path(shots) / f"review-{name}.png")

    page.on("dialog", confirm)
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    _, groups = profiles(page, base + "/api/settings/credentials", model)
    before = records()
    assert before[key]["review"]["reason"] == OLD_REASON
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    page.get_by_role("button", name="待审核").click()
    history = page.locator("details.review-box").filter(has_text="审核记录")
    history.locator("> summary").click()
    expect(history).to_contain_text("previous-model")
    button("查看审核理由").click()
    expect(history).to_contain_text(OLD_REASON)
    page.locator("summary").filter(has_text="AI 审核").click()
    page.get_by_label("审核模式", exact=True).select_option("full")
    page.get_by_label("审核配置组", exact=True).select_option(groups["text"])
    page.get_by_label("审核范围", exact=True).select_option("range")
    for name in ("起始章", "结束章"):
        page.get_by_label(name, exact=True).fill("36")
    skipped = submit("估算审核用量")["estimate"]
    assert skipped["count"] == 0 and skipped["skipped"] == 1
    page.get_by_label("重新审核 AI 留给人工的草稿").check()
    estimate = submit("估算审核用量")["estimate"]
    assert estimate["count"] == 1 and not model.calls
    print("PASS legacy reviews load without trace data and require explicit retry")

    job = submit("开始审核 1 条")["job"]
    assert "含后文" in prompts[-1]
    assert "24000" in prompts[-1].replace(",", "")
    done = wait_for_job(page, base, job)
    assert done["state"] == "done", done
    assert len(model.calls) <= estimate["max_calls"]
    assert FUTURE in model.calls[1]["messages"][-1]["content"]
    # A cross-chapter hint can initiate a fresh verification but cannot be
    # included in the independent, time-bounded decision about chapter 36.
    assert FUTURE not in str(model.calls[2:])
    followup = prompt(model.calls[2]["messages"])["drafts"][0]
    passages = followup["window"]["passages"]
    assert any(r["paragraph"] == 55 and JOB in r["text"] for r in passages)
    tools = {t["function"]["name"] for t in model.calls[0]["tools"]}
    assert {"search_source", "read_passage", "search_rag"} <= tools
    results = {
        m["tool_call_id"]: m["content"]
        for m in model.calls[-1]["messages"]
        if m["role"] == "tool"
    }
    assert PAST in results["call_read_passage"]
    assert PAST in results["call_search_rag"]
    after = records()
    assert all(before[i] == after[i] for i in legacy)
    assert (work / ".observer.json").read_text(encoding="utf-8") == checkpoint
    assert after[key]["status"] == "approved" and after[key]["value"] == FIXED
    assert after[key]["paragraph"] == 53 and after[key]["quote"] == NAME
    assert any(
        c["paragraph"] == 55 and c["quote"] == JOB for c in after[key]["citations"]
    )
    assert FUTURE not in str(after[key])
    print("PASS mandatory second look, cross-chapter lookups and scoped correction")

    latest = page.request.get(api + "/story").json()["review_batches"][0]["trace"]
    assert latest["attempts"] == len(model.calls)
    assert latest["queries"] >= 3
    for private in (PAST, FUTURE, "银色徽记", JOB, KEYS["text"]):
        assert private not in str(latest)
    expect(history).to_contain_text("修正 1")
    trace = history.locator("summary").filter(has_text="查证记录")
    trace.click()
    expect(history).to_contain_text("第 36 章 · 第 53～55 段")
    expect(history).to_contain_text("第 38 章 · 第 1 段")
    expect(history).to_contain_text("回退到词语匹配")
    expect(history).not_to_contain_text(FUTURE)
    expect(history).not_to_contain_text(KEYS["text"])
    layouts("trace", history)
    button("记忆树").click()
    tree = page.locator(".story-tree")
    tree.locator(".roots > li > button").filter(has_text="沈心").click()
    tree.locator(".branches > li > button").filter(has_text="身份").click()
    row = tree.locator("article.entry").filter(has_text=FIXED)
    expect(row).to_contain_text(NAME)
    row.locator("summary").filter(has_text="补充证据").click()
    expect(row).to_contain_text(JOB)
    layouts("citations", row)
    button("第 36 章 · 原文第 55 段").click()
    expect(page.locator(".parallel.reviewing")).to_contain_text(JOB)
    assert not errors, errors
    print(
        "PASS private trace summary, responsive layout and citation jump to paragraph 55"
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
