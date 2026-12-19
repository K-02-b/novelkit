"""Exercise a legacy book, versioning, native tool calls and review on loopback."""

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, TEXT_MODEL, profiles
from browser_webpanel import BOOK, TOKEN, FakeModel, fixture
from playwright.sync_api import expect, sync_playwright

OLD_ROLE = "夏尔是灯塔守卫"
NEW_ROLE = "夏尔成为了港口领主"
OLD_DRAFT = "阿九拾起了红色宝石"
UNCERTAIN = "白雪可能到过北方灯塔"
HIDDEN = "夏尔取回了黑曜石钥匙"
IGNORED = "夏尔完成了夜间巡逻"
NEW_DRAFT = "夏尔点燃了蓝色灯笼"
REASON = "原文明示了这件事，未发现冲突。"
SHOTS = os.getenv("WORKFLOW_SHOTS")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def legacy_book(work):
    """Create v1 data without using the current database writer or extractor."""
    lines = [
        ("identity", OLD_ROLE, "approved", 1),
        ("event", OLD_DRAFT, "pending", 1),
        ("event", UNCERTAIN, "pending", 1),
        ("event", HIDDEN, "approved", 10),
        ("event", IGNORED, "rejected", 1),
    ]
    source = "\n".join(value + "。" for _, value, _, _ in lines)
    for n, chapter in enumerate(["", source, NEW_ROLE + "。", NEW_DRAFT + "。"]):
        (work / f"{n}_origin.txt").write_text(chapter, encoding="utf-8")
    checkpoint = json.dumps({"1": digest(source), "2": digest(NEW_ROLE + "。")})
    (work / ".observer.json").write_text(checkpoint, encoding="utf-8")
    ids = {}
    with closing(sqlite3.connect(work / "story.sqlite3")) as db, db:
        db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE book (singleton INTEGER PRIMARY KEY,version TEXT,learning INTEGER,viewpoint TEXT);
            INSERT INTO book VALUES (1,'legacy-version',0,'');
            CREATE TABLE facts (id TEXT PRIMARY KEY,fingerprint TEXT UNIQUE,status TEXT,revealed INTEGER,payload TEXT);
        """)
        for pos, (kind, value, status, chapter) in enumerate(lines, 1):
            item = {
                "kind": kind,
                "chapter": 1,
                "paragraph": pos,
                "value": value,
                "subject": value[:2],
                "object": "",
                "quote": value + "。",
                "digest": digest(value + "。"),
                "known_by": [],
                "known_from": None,
                "revealed": chapter,
                "until": None,
            }
            ids[value] = uuid.uuid4().hex
            fingerprint = digest(json.dumps(item, sort_keys=True, ensure_ascii=False))
            db.execute(
                "INSERT INTO facts VALUES (?,?,?,?,?)",
                (ids[value], fingerprint, status, chapter, json.dumps(item)),
            )
    return ids, checkpoint


class AgentModel(FakeModel):
    """Ask the actual worker to find a character, then inspect its version history."""

    def query(self, body, name, args):
        call = {
            "type": "function",
            "id": "call_" + name,
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        self.respond(body, {"content": None, "tool_calls": [call]}, "tool_calls")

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
        if group == "art":
            drafts = json.loads(last["content"])["drafts"]
            result = {
                "reviews": [
                    {
                        "id": d["id"],
                        "decision": "approve",
                        "basis": "uncertain" if d["value"] == UNCERTAIN else "direct",
                        "reason": "白雪的去向未经证实。"
                        if d["value"] == UNCERTAIN
                        else REASON,
                        "evidence": "quote",
                    }
                    for d in drafts
                ]
            }
        elif last["role"] == "user":
            return self.query(body, "search_memory", {"query": "夏尔"})
        elif last.get("tool_call_id") == "call_search_memory":
            current = json.loads(last["content"])[0]
            return self.query(body, "get_history", {"id": current["id"]})
        else:
            result = {
                "facts": [
                    {
                        "kind": "event",
                        "subject": "夏尔",
                        "quote": NEW_DRAFT + "。",
                        "paragraph": 1,
                        "value": NEW_DRAFT,
                    }
                ]
            }
        self.respond(body, {"content": json.dumps(result)}, "stop")

    def respond(self, body, message, finish):
        self.reply(
            {
                "id": "local",
                "object": "chat.completion",
                "model": body["model"],
                "created": 1700000000,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": finish,
                        "message": {"role": "assistant", **message},
                    }
                ],
            }
        )


def run(page, root, base, model):
    model.RequestHandlerClass = AgentModel
    work = root / "works" / BOOK
    legacy, checkpoint = legacy_book(work)
    creds = base + "/api/settings/credentials"
    api = base + "/api/works/" + quote(BOOK)
    errors, confirmations = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def consent(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on("dialog", consent)
    page.set_default_timeout(10000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def field(name):
        return page.get_by_label(name, exact=True)

    def submit(action, name):
        with page.expect_response(api + "/" + action) as response:
            button(name).click()
        result = response.value
        assert result.ok, result.text()
        data = result.json()
        if "job" in data:
            completed = wait_for_job(page, base, data["job"])
            assert completed["state"] == "done", completed
            assert "fixture-only-" not in json.dumps(completed)
        return data

    def items():
        data = page.request.get(api + "/story").json()
        return {row["value"]: row for row in data["items"]}

    def layouts(stage):
        for width in [1360, 320, 390]:
            page.set_viewport_size({"width": width, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator("main").evaluate(
                "el => el.scrollWidth <= el.clientWidth + 1"
            ), (stage, width)
            if SHOTS and (width == 390 or (stage == "tree" and width == 320)):
                page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                suffix = "-320" if width == 320 else ""
                page.screenshot(
                    path=Path(SHOTS) / f"agents-{stage}{suffix}.png", full_page=True
                )

    tree = page.locator(".story-tree")

    def expand(person, kind):
        button("记忆管理").click()
        tree.locator(".roots > li > button").filter(has_text=person).click()
        tree.locator(".branches > li > button").filter(has_text=kind).click()

    def revise(operation, chapter, value):
        tree.locator("summary").filter(has_text="管理记录").click()
        button("新增版本").click()
        page.get_by_role("combobox", name="变更类型").select_option(operation)
        field("来源章号").fill(str(chapter))
        field("原文段号").fill("1")
        expect(page.locator("form .pair").filter(has_text=value)).to_be_visible()
        button("引用整段").click()
        field("事实说明").fill(value)
        field("读者知晓章").fill(str(chapter))
        submit("story", "保存为待审核")
        row = page.locator("article.entry").filter(has_text=value)
        with page.expect_response(api + "/story") as response:
            row.get_by_role("button", name="确认使用").click()
        assert response.value.ok, response.value.text()

    def preview(chapter):
        version = page.request.get(api + f"/text/{chapter}").json()["version"]
        response = page.request.post(
            api + f"/memory/{chapter}/preview", data={"chapter_version": version}
        )
        assert response.ok, response.text()
        return [r["value"] for r in response.json()["facts"]]

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    state, groups = profiles(page, creds, model)
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    expect(field("审核模式")).to_have_value("manual")
    expand("夏尔", "身份")
    role = tree.locator("article.entry").filter(has_text=OLD_ROLE)
    expect(role).to_contain_text("已确认")
    rows = items()
    assert {key: item["id"] for key, item in rows.items()} == legacy
    assert rows[IGNORED]["status"] == "rejected"
    assert rows[OLD_DRAFT]["status"] == "pending"
    assert not model.calls
    layouts("tree")
    print("PASS v1 rows, IDs and decisions survive loading a legacy tree")

    revise("update", 2, NEW_ROLE)
    rows = items()
    assert rows[OLD_ROLE]["status"] == rows[NEW_ROLE]["status"] == "approved"
    assert rows[NEW_ROLE]["target_id"] == legacy[OLD_ROLE]
    assert rows[NEW_ROLE]["node_id"] == rows[OLD_ROLE]["node_id"]
    expand("夏尔", "身份")
    history = tree.locator("details.history")
    history.locator("> summary").click()
    expect(history.get_by_text(OLD_ROLE, exact=True)).to_be_visible()
    expect(history.get_by_text(NEW_ROLE, exact=True)).to_be_visible()
    layouts("history")
    button("查看此版本").click()
    expect(tree.locator("article .pair")).to_contain_text(OLD_ROLE)
    assert preview(1) == [OLD_ROLE] and preview(2) == [NEW_ROLE]
    print("PASS update from a legacy node, distinct versions and shared history")

    page.get_by_role("button", name="审核中心").click()
    page.get_by_label("审核模式", exact=True).select_option("smart")
    page.get_by_role("button", name="全选全部待审").click()
    expect(field("审核模式")).to_have_value("smart")
    field("审核配置组").select_option(groups["art"])
    expect(field("审核模型")).to_have_value("default-art")
    estimate = submit("review", "估算审核用量")["estimate"]
    assert estimate["count"] == 2 and not model.calls
    layouts("review")
    submit("review", "开始审核 2 条")
    assert len(model.calls) == 1 and model.calls[0]["model"] == "default-art"
    assert (work / ".observer.json").read_text() == checkpoint
    reviewed = items()
    draft = reviewed[OLD_DRAFT]
    assert draft["status"] == "approved" and draft["review"]["reason"] == REASON
    assert reviewed[UNCERTAIN]["status"] == "pending"
    assert reviewed[UNCERTAIN]["review"]["decision"] == "pending"
    expect(page.locator("article.entry").filter(has_text=UNCERTAIN)).to_contain_text(
        "需人工"
    )
    expand("阿九", "事件")
    expect(tree).to_contain_text(REASON)
    layouts("reason")
    button("任务通知").click()
    page.get_by_role("link", name="查看审核记录").click()
    expect(page.locator("details.review-box[open]")).to_contain_text("智能审核")
    button("查看审核理由").click()
    reasons = page.locator("details.review-box[open]")
    expect(reasons).to_contain_text(REASON)
    expect(reasons).to_contain_text(reviewed[UNCERTAIN]["review"]["reason"])
    layouts("batch")
    submit("story", "撤销本批")
    undone = items()
    assert undone[OLD_DRAFT]["status"] == "pending"
    assert not any(undone[x].get("review") for x in [OLD_DRAFT, UNCERTAIN])
    print(
        "PASS independent review of old drafts, reasons and undo without re-extraction"
    )

    button("逐章分析").click()
    expect(field("审核模式")).to_have_value("manual")
    field("分析配置组").select_option(groups["text"])
    field("分析模型").click()
    page.locator(f'.combo-option[data-value="{TEXT_MODEL}"]').click()
    field("审核模式").select_option("smart")
    expect(field("审核配置组")).to_have_value(groups["art"])
    expect(field("审核模型")).to_have_value("default-art")
    estimate = submit("observer", "估算用量")["estimate"]
    assert estimate["chapters"] == 1 and estimate["skipped"] == 2
    assert estimate["review"]["model"] == "default-art"
    assert len(model.calls) == 1
    layouts("plan")
    submit("observer", "开始分析 1 章")
    first, second, third, review = model.calls[1:]
    assert all(call["model"] == TEXT_MODEL for call in [first, second, third])
    assert review["model"] == "default-art"
    assert {"search_memory", "get_history"} <= {
        tool["function"]["name"] for tool in first["tools"]
    }
    search, history = second["messages"][-1], third["messages"][-1]
    assert search["role"] == "tool" and search["tool_call_id"] == "call_search_memory"
    assert history["role"] == "tool" and history["tool_call_id"] == "call_get_history"
    assert [r["value"] for r in json.loads(search["content"])] == [NEW_ROLE]
    assert {r["value"] for r in json.loads(history["content"])} == {OLD_ROLE, NEW_ROLE}
    sent = json.dumps([first, second, third], ensure_ascii=False)
    assert HIDDEN not in sent and IGNORED not in sent
    rows = items()
    assert rows[NEW_DRAFT]["status"] == "approved"
    assert rows[OLD_DRAFT]["status"] == "pending"
    assert rows[IGNORED]["status"] == "rejected"
    assert page.request.get(creds).json() == state
    assert TEXT_MODEL in confirmations[-1] and "default-art" in confirmations[-1]
    page.reload()
    expect(field("审核模式")).to_have_value("manual")
    stored = page.evaluate("JSON.stringify([localStorage, sessionStorage])")
    assert not any(key in stored for key in KEYS.values())
    print(
        "PASS chapter checkpoints, native tool call, filtered history and separate review"
    )

    end = "夏尔不再担任港口领主"
    (work / "4_origin.txt").write_text(end + "。", encoding="utf-8")
    expand("夏尔", "身份")
    revise("archive", 4, end)
    assert preview(1) == [OLD_ROLE] and preview(2) == [NEW_ROLE]
    assert preview(4) == [NEW_DRAFT]
    assert not errors, errors
    print("PASS archiving an identity preserves earlier history and unrelated events")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
