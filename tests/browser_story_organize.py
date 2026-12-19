"""Run the whole-book organizer through Chromium and a private loopback model."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

from browser_continuity import wait_for_job
from browser_cover import KEYS, TEXT_MODEL, profiles
from browser_story_agents import AgentModel, digest
from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story

CALL = "艾薇儿称呼夏尔为“夏尔大人”。"
REPEAT = "艾薇儿对夏尔的称呼是“夏尔大人”。"
FIRST = "艾薇儿问：“夏尔大人，你这是要跑路吗？”"
SECOND = "艾薇儿在门口叫道：“夏尔大人，请留步！”"
WITNESS = "她又叫了一声“夏尔大人”。"
IGNORED = "艾薇儿叫夏尔师父的传闻并不可靠。"


def seed(work):
    chapters = {
        1: [FIRST, "阿九是水手。", IGNORED],
        2: [SECOND, WITNESS, "阿九已经升为船长。"],
    }
    progress = {}
    for number, lines in chapters.items():
        raw = "\n".join(lines)
        (work / f"{number}_origin.txt").write_text(raw, encoding="utf-8")
        progress[str(number)] = digest(raw)
    (work / ".observer.json").write_text(json.dumps(progress), encoding="utf-8")
    relation = {
        "kind": "relationship",
        "subject": "艾薇儿",
        "object": "夏尔",
        "topic": "称呼",
    }
    occupation = {"kind": "identity", "subject": "阿九", "topic": "职业"}
    facts = [
        {
            **fields,
            "chapter": n,
            "paragraph": p,
            "quote": chapters[n][p - 1],
            "value": value,
        }
        for fields, n, p, value in (
            (relation, 1, 1, CALL),
            (relation, 2, 1, REPEAT),
            (occupation, 1, 2, "阿九是水手。"),
            (occupation, 2, 3, "阿九是船长。"),
            (relation, 1, 3, "艾薇儿称夏尔为师父。"),
        )
    ]
    ids = []
    story.add_drafts(work, facts, inserted_ids=ids)
    proof = story.review_citations(
        work,
        facts[1],
        [{"chapter": 2, "paragraph": 2, "quote": WITNESS}],
        {(2, 2): {WITNESS}},
    )
    with story._database(work, write=True) as db:
        story.revise_draft(work, db, ids[1], "approve", citations=proof)
        # Plain manual approvals remain eligible for this opt-in operation.
        story._change_status(work, db, "approve", ids[:2])
        story._change_status(work, db, "approve", ids[2:4], actor="ai")
        story._change_status(work, db, "reject", [ids[4]])
        story._changed(db)
    return ids


class OrganizerModel(AgentModel):
    def do_POST(self):
        if (
            self.path != "/text/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer " + KEYS["text"]
        ):
            return self.send_error(403)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(body)
        pairs = json.loads(body["messages"][-1]["content"])["pairs"]
        decisions = [
            {
                "id": pair["candidate"]["id"],
                "decision": "merge" if pair["candidate"]["value"] == REPEAT else "keep",
            }
            for pair in pairs
        ]
        self.respond(body, {"content": json.dumps({"decisions": decisions})}, "stop")


def run(page, root, base, model):
    model.RequestHandlerClass = OrganizerModel
    work = root / "works" / BOOK
    main, repeat, original, changed, ignored = seed(work)
    protected = {
        path: path.read_bytes()
        for path in [work / ".observer.json", *work.glob("*.txt")]
    }
    api = base + "/api/works/" + quote(BOOK)
    creds = base + "/api/settings/credentials"
    errors, dialogs = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(10000)

    def confirm(dialog):
        dialogs.append(dialog.message)
        if len(dialogs) == 1:
            dialog.dismiss()
        else:
            dialog.accept()

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def submit(name, endpoint="review"):
        with page.expect_response(f"{api}/{endpoint}") as event:
            button(name).click()
        result = event.value
        assert result.ok, result.text()
        if endpoint == "review":
            payload = result.request.post_data_json
            assert payload["mode"] == "organize" and payload["model"] == TEXT_MODEL
            assert "api_key" not in payload
        return result.json()

    def snapshot():
        resp = page.request.get(api + "/story").json()
        return {r["id"]: r for r in resp["items"]}, resp["review_batches"]

    def layouts(stage, section):
        for width in (1360, 320, 390):
            page.set_viewport_size({"width": width, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for box in (page.locator("main"), section):
                assert box.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), (
                    stage,
                    width,
                )
        if directory := os.getenv("WORKFLOW_SHOTS"):
            section.screenshot(path=Path(directory) / f"organize-{stage}.png")

    page.on("dialog", confirm)
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    card = page.locator(".work").filter(has_text=BOOK)
    expect(card).to_be_visible()
    settings, groups = profiles(page, creds, model)
    before, _ = snapshot()
    assert all(r["status"] != "pending" for r in before.values())
    card.get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="全书逐章分析").click()
    button("记忆管理").click()
    page.get_by_label("记忆管理功能").select_option("organize")
    expect(page.get_by_text("全书记忆整理", exact=True)).to_be_visible()
    page.get_by_label("整理配置组", exact=True).select_option(groups["text"])
    page.get_by_label("整理模型", exact=True).click()
    page.locator(f'.combo-option[data-value="{TEXT_MODEL}"]').click()
    estimate = submit("估算整理用量")["estimate"]
    assert estimate["count"] == 2 and estimate["groups"] == 2, estimate
    assert not model.calls and snapshot()[0] == before
    layouts("estimate", page.locator(".story-memory"))
    print(
        "PASS whole-book organization is available without pending drafts and estimates locally"
    )

    button("开始整理 2 条").click()
    assert TEXT_MODEL in dialogs[-1] and "整理" in dialogs[-1]
    assert not model.calls and snapshot()[0] == before
    job = submit("开始整理 2 条")["job"]
    assert job["kind"] == "story-organize"
    assert TEXT_MODEL in dialogs[-1] and "整理" in dialogs[-1]
    completed = wait_for_job(page, base, job)
    assert completed["state"] == "done", completed
    assert "fixture-only-" not in str(completed)
    assert 0 < len(model.calls) <= estimate["max_calls"]
    assert all(call["model"] == TEXT_MODEL for call in model.calls)
    pairs = [
        pair
        for call in model.calls
        for pair in json.loads(call["messages"][-1]["content"])["pairs"]
    ]
    assert {(r["base"]["id"], r["candidate"]["id"]) for r in pairs} == {
        (main, repeat),
        (original, changed),
    }
    assert IGNORED not in str(model.calls)
    assert WITNESS in str(model.calls)
    assert settings == page.request.get(creds).json()
    after, batches = snapshot()
    assert set(before) == set(after)
    assert all(before[i] == after[i] for i in (main, original, changed, ignored))
    child = after[repeat]
    assert child["operation"] == "merge" and child["target_id"] == main
    assert child["review"]["mode"] == "organize"
    assert child["status"] == "approved" and child["value"] == CALL
    assert (
        child["quote"] == SECOND and child["citations"] == before[repeat]["citations"]
    )
    assert (
        child["revisions"][: len(before[repeat]["revisions"])]
        == before[repeat]["revisions"]
    )
    assert batches[0]["mode"] == "organize" and batches[0]["merged"] == 1
    print(
        "PASS the selected model merges a repeated title, preserving evidence and a job change"
    )

    history = page.locator("summary").filter(has_text="整理记录")
    expect(history).to_be_visible()
    page.get_by_label("记忆管理功能").select_option("tree")
    tree = page.locator(".story-tree")
    tree.locator(".roots > li > button").filter(has_text="艾薇儿").click()
    tree.locator(".branches > li > button").filter(has_text="关系").click()
    expect(tree).to_contain_text("合并出处")
    expect(tree).to_contain_text(SECOND)
    tree.locator("summary").filter(has_text="补充证据").first.click()
    expect(tree.get_by_text(WITNESS, exact=True)).to_be_visible()
    tree.locator("details.history > summary").click()
    expect(tree.get_by_role("button", name="第 1 章 · 原文第 1 段")).to_be_visible()
    layouts("sources", tree)

    button("任务通知").click()
    page.get_by_role("link", name="查看整理记录").click()
    expect(history).to_be_visible()
    expect(button("撤销本批")).to_be_enabled()
    expect(page.get_by_label("整理模型", exact=True)).to_have_value(TEXT_MODEL)
    button("查看整理理由").click()
    expect(history.locator("..")).to_contain_text("主记录 · 第 1 章 · " + CALL)
    expect(history.locator("..")).to_contain_text("修改前 · " + REPEAT)
    layouts("history", history.locator(".."))
    submit("撤销本批", "story")
    expect(history.locator("..")).to_contain_text("已撤销")
    restored, batches = snapshot()
    assert batches[0]["undone"]
    assert restored[repeat]["revisions"][-1]["action"] == "unmerge"
    assert "review" not in restored[repeat]
    assert len(dialogs) == 3
    for key in before:
        for field in (
            "status",
            "value",
            "operation",
            "target_id",
            "quote",
            "citations",
        ):
            assert restored[key].get(field) == before[key].get(field)
    assert all(path.read_bytes() == raw for path, raw in protected.items())
    assert not errors, errors
    print(
        "PASS notification link, responsive history and atomic undo without re-extraction"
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
