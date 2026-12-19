"""Exercise the same whole-book approval and AI review in all three queues."""

import json
import os
import shutil

from browser_cover import TEXT_MODEL
from browser_planning import Planner, PlanningModel
from browser_planning_review import seed
from browser_webpanel import fixture
from playwright.sync_api import expect, sync_playwright

from novelkit import story


class Reviewer(PlanningModel):
    def proposal(self, body):
        data = json.loads(body["messages"][-1]["content"])
        votes = [
            {"index": row["index"], "evidence": [0]} for row in data.get("plans", [])
        ] or [
            {"id": row["id"], "basis": "direct", "evidence": "quote"}
            for row in data["drafts"]
        ]
        for vote in votes:
            vote.update(decision="approve", reason="原文明示。")
        return {"reviews": votes}


def seed_queues(work):
    seed(work)
    # This test needs every pending term to be eligible, including the last page.
    (work / "glossary.json").write_text("{}", encoding="utf-8")
    source = (work / "1_origin.txt").read_text(encoding="utf-8")
    drafts = [
        dict(
            kind="event",
            subject=line.removesuffix("位于港口。"),
            value=line,
            quote=line,
            chapter=1,
            paragraph=i,
        )
        for i, line in enumerate(source.splitlines(), 1)
    ]
    ids = []
    story.add_drafts(work, drafts, inserted_ids=ids)
    for action, key in zip(("approve", "reject"), ids[-2:]):
        story.update(
            work, dict(version=story.book(work)["version"], action=action, ids=[key])
        )


def run(page, root, base, model):
    ui = Planner(page, root, base, model)
    model.RequestHandlerClass = Reviewer
    seed_queues(ui.work)
    ui.open()
    page.locator(".topbar").get_by_role("button", name="作品管理").click()
    page.get_by_role("link", name="审核中心", exact=True).click()

    def records():
        facts = story.book(ui.work)["items"]
        return {row["id"]: row for row in [*facts, *ui.records()]}

    def post(label, action):
        with page.expect_response(
            lambda r: (
                r.request.method == "POST"
                and r.url.startswith(ui.api + "/")
                and r.request.post_data_json.get("action") == action
            )
        ) as event:
            ui.button(label).click()
        response = event.value
        assert response.ok, response.text()
        return response.request.post_data_json, response.json()

    for kind, label in (
        ("event", "剧情记忆"),
        ("character", "人物规划"),
        ("term", "术语规划"),
    ):
        ui.button(label).click()
        before = records()
        ids = {
            key
            for key, row in before.items()
            if row["kind"] == kind and row["status"] == "pending"
        }
        assert len(ids) == 22
        fact = kind == "event"
        mode = ui.field("审核模式")
        status = ui.field("审核状态" if fact else "规划状态")
        expect(mode).to_have_value("manual")
        expect(status).to_have_value("pending")
        ui.button("全选全部待审").click()
        expect(page.get_by_text("已选 22 条", exact=True)).to_be_visible()
        search = ui.field("搜索剧情记忆" if fact else "搜索规划")
        search.fill("雾港")
        expect(ui.button("确认所选")).to_have_count(0)
        ui.button("全选匹配待审").click()
        expect(page.get_by_text("已选 21 条", exact=True)).to_be_visible()
        search.clear()
        for other in ("approved", "rejected", "manual"):
            status.select_option(other)
            expect(ui.button("全选全部待审")).to_have_count(0)
            expect(ui.button("确认所选")).to_have_count(0)
        # Include non-pending rows on screen. The AI and manual requests must
        # still select just the 22 pending IDs.
        status.select_option("")
        ui.button("全选全部待审").click()
        expect(ui.button("确认所选")).to_be_enabled()
        expect(ui.button("忽略所选")).to_be_enabled()
        mode.select_option("full")
        expect(page.get_by_text("审核范围 · 已勾选 22 条", exact=True)).to_be_visible()
        ui.choose("审核" if fact else "规划审核", "text", TEXT_MODEL)
        prefix = "" if fact else "review-"
        calls = len(model.calls)
        opts, _ = post("估算审核用量", prefix + "estimate")
        assert opts["mode"] == "full" and set(opts["ids"]) == ids
        start = "开始审核 22 条"
        expect(ui.button(start)).to_be_enabled()
        ui.button("清空选择").click()
        expect(ui.button(start)).not_to_be_visible()
        expect(ui.button("估算审核用量")).to_be_disabled()
        ui.button("全选全部待审").click()
        post("估算审核用量", prefix + "estimate")
        assert len(model.calls) == calls
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        opts, result = post(start, prefix + "start")
        assert opts["consent"] and opts["mode"] == "full" and set(opts["ids"]) == ids
        ui.job(result)
        sent = set()
        for request in model.calls[calls:]:
            assert request["model"] == TEXT_MODEL
            data = json.loads(request["messages"][-1]["content"])
            if fact:
                sent.update(draft["id"] for draft in data["drafts"])
            else:
                assert data["kind"] == kind
                sent.update(item["plan"]["entity"] for item in data["plans"])
        assert sent == (ids if fact else {before[key]["entity"] for key in ids})
        after = records()
        for key, row in before.items():
            if key in ids:
                assert after[key]["status"] == "approved"
                assert after[key]["review"]["mode"] == "full"
            else:
                assert after[key] == row

        # Rewind the AI batch and handle the identical scope manually.
        page.locator("summary").filter(has_text="审核记录").click()
        post("撤销本批", "undo_review" if fact else "review-undo")
        mode.select_option("manual")
        ui.button("全选全部待审").click()
        approve = page.viewport_size["width"] == 320
        decision = "approve" if approve else "reject"
        opts, _ = post(
            "确认所选" if approve else "忽略所选", decision if fact else "batch"
        )
        assert set(opts["ids"]) == ids
        rows = records()
        assert {rows[key]["status"] for key in ids} == {
            "approved" if approve else "rejected"
        }
        print(
            "PASS",
            label,
            page.viewport_size["width"],
            "full review, undo and",
            decision,
        )
    ui.check()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            for width in (320, 1360):
                with fixture() as installation:
                    tab = browser.new_page(viewport={"width": width, "height": 844})
                    run(tab, *installation)
                    tab.close()
        finally:
            browser.close()
