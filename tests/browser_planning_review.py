"""Exercise both planning review queues in a private temporary panel."""

import json
import os
import re
import shutil
import sys

from browser_continuity import wait_for_job
from browser_cover import TEXT_MODEL
from browser_planning import Planner, PlanningModel
from browser_webpanel import ROOT, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import planning

LOCKED = "雾港灯塔21"


def seed(work):
    """Pre-existing proposals, including manual decisions and a protected term."""
    for chapter, kind, subject in ((1, "character", "守卫"), (2, "term", "灯塔")):
        names = [f"雾港{subject}{n:02}" for n in range(1, 22)]
        names += [f"{place}{subject}" for place in ("北岸", "东海", "西岬")]
        lines = [f"{name}位于港口。" for name in names]
        (work / f"{chapter}_origin.txt").write_text("\n".join(lines), encoding="utf-8")
        plans = []
        for pos, (name, line) in enumerate(zip(names, lines), 1):
            rule = {"start": chapter, "instruction": "保留编号。"}
            if kind == "term":
                rule["translation"] = f"Lighthouse {pos}"
            plans.append(
                {
                    "entity": name,
                    "attribute": "所在位置",
                    "truth": "位于港口。",
                    "rules": [rule],
                    "evidence": [{"chapter": chapter, "paragraph": pos, "quote": line}],
                }
            )
        planning.publish(work, kind=kind, model="legacy", plans=plans, completed={})
        book = planning.book(work)
        for item, action in zip(book["items"][-2:], ("approve", "reject")):
            book = planning.update(
                work, {"version": book["version"], "action": action, "id": item["id"]}
            )
    (work / "glossary.json").write_text(
        json.dumps({"fixed_terms": {LOCKED: "Beacon Tower"}}), encoding="utf-8"
    )


def manual(ui):
    page = ui.page
    opening = page.locator("summary").filter(has_text="批量审核")
    selected = page.get_by_role("checkbox", name=re.compile(r"^选择规划 "))
    reviewed = {r["id"]: r for r in ui.records() if r["status"] != "pending"}
    assert len(reviewed) == 4

    opening.click()
    expect(selected).to_have_count(20)
    ui.field("规划审核方式").select_option("full")
    preview = ui.button("估算审核用量")
    expect(preview).to_be_disabled()
    selected.first.check()
    assert ui.post(preview)["estimate"]["total"] == 1
    ui.field("规划每页条数").select_option("10")
    expect(selected.first).to_be_checked()
    ui.button("下一页").click()
    selected.first.check()
    expect(page.get_by_text("审核范围 · 已勾选 2 条")).to_be_visible()
    ui.field("规划每页条数").select_option("20")
    expect(selected.first).to_be_checked()
    expect(selected.nth(10)).to_be_checked()
    with page.expect_response(
        lambda r: r.url == ui.api + "/planning" and r.request.method == "GET"
    ):
        ui.button("刷新翻译规划").click()
    assert ui.post(preview)["estimate"]["total"] == 2
    ui.field("搜索规划").fill("雾港")
    expect(preview).to_be_disabled()
    expect(ui.button("开始审核 2 条")).not_to_be_visible()
    ui.button("全选匹配待审").click()
    expect(page.get_by_text("审核范围 · 已勾选 21 条")).to_be_visible()
    ui.button("清空选择").click()
    expect(preview).to_be_disabled()
    ui.field("搜索规划").clear()
    expect(preview).to_be_disabled()
    ui.field("规划审核方式").select_option("manual")
    print("PASS approval never expands an empty, filtered or refreshed selection")

    ui.field("全选当前页").check()
    expect(selected.first).to_be_checked()
    ui.button("下一页").click()
    expect(selected).to_have_count(2)
    expect(selected.first).not_to_be_checked()
    ui.button("全选全部待审").click()
    expect(selected.last).to_be_checked()
    selected.last.uncheck()
    expect(ui.field("全选当前页")).not_to_be_checked()
    ui.layout("planning-batch")
    ui.field("搜索规划").fill("雾港")
    expect(ui.button("批量确认")).not_to_be_visible()
    ui.button("全选匹配待审").click()
    result = ui.post(ui.button("批量确认"))
    assert result["batch"]["changed"] == 21 and not result["batch"]["skipped"]
    assert "21" in ui.confirmations[-1]
    ui.field("搜索规划").clear()
    expect(selected).to_have_count(1)
    selected.first.check()
    assert ui.post(ui.button("批量忽略"))["batch"]["changed"] == 1
    expect(selected).to_have_count(0)
    assert all(
        r["status"] == "pending"
        for r in ui.records()
        if r["entity"].startswith("雾港灯塔")
    )
    print(
        "PASS page, search and individual choices affect only selected pending character plans"
    )

    ui.button("术语审定").click()
    opening.click()
    ui.button("全选全部待审").click()
    result = ui.post(ui.button("批量确认"))
    assert "22" in ui.confirmations[-1]
    assert result["batch"]["changed"] == 21
    (skipped,) = result["batch"]["skipped"]
    assert "Beacon Tower" in skipped["reason"]
    expect(page.get_by_text("跳过 1 条", exact=False).first).to_be_visible()
    page.reload()
    rows = ui.records()
    assert {r["id"]: r for r in rows if r["id"] in reviewed} == reviewed
    assert next(r for r in rows if r["entity"] == "北岸守卫")["status"] == "rejected"
    (pending,) = [r for r in rows if r["status"] == "pending"]
    assert pending["entity"] == LOCKED and pending["id"] == skipped["id"]
    assert not ui.model.calls
    print(
        "PASS cross-page term approval skips manual locks and preserves previous decisions"
    )


def backlog(work):
    first = ["夏尔是领主。", "艾薇儿把不死和疾风都列为禁忌之力。"]
    last = ["艾薇儿原来是精灵。", "不死能使亡灵在死亡后复活。"]
    for chapter, lines in ((3, first), (4, last)):
        (work / f"{chapter}_origin.txt").write_text("\n".join(lines), encoding="utf-8")
    for pos, (kind, pair) in enumerate(
        (("character", ("夏尔", "艾薇儿")), ("term", ("疾风", "不死"))), 1
    ):
        proposals = []
        for i, name in enumerate(pair):
            rule = {"start": 3, "instruction": "保留原文称谓。"}
            if kind == "term":
                rule["translation"] = ("Gale", "Immortality")[i]
            quote = (first, last)[i][pos - 1]
            proposals.append(
                {
                    "entity": name,
                    "attribute": "身份",
                    "truth": quote,
                    "revealed_at": 3 + i,
                    "rules": [rule],
                    "evidence": [{"chapter": 3 + i, "paragraph": pos, "quote": quote}],
                }
            )
        planning.publish(work, kind=kind, model="legacy", plans=proposals, completed={})


class Reviewer(PlanningModel):
    def proposal(self, body):
        payload = json.loads(body["messages"][-1]["content"])
        return {
            "reviews": [
                {"index": row["index"], "decision": "approve", "reason": "引文明确。"}
                for row in payload["plans"]
            ]
        }


def smart(ui):
    backlog(ui.work)
    ui.model.RequestHandlerClass = Reviewer
    before = {r["entity"]: r for r in ui.records()}
    page = ui.page
    page.reload()
    for kind, label, group, model, names in (
        ("character", "人物分析", "text", TEXT_MODEL, ("夏尔", "艾薇儿")),
        ("term", "术语审定", "art", "default-art", ("疾风", "不死")),
    ):
        ui.button("人物全局分析" if kind == "character" else "术语审定").click()
        page.locator("summary").filter(has_text="批量审核").click()
        ui.field("规划审核方式").select_option("smart")
        if kind == "term":
            for name in names:
                page.get_by_role(
                    "checkbox", name=re.compile("^选择规划 " + name)
                ).check()
        else:
            ui.button("全选全部待审").click()
        ui.choose("规划审核", group, model)
        expect(ui.field(label + "配置组")).to_have_value(ui.groups["global"])
        calls = len(ui.model.calls)
        estimate = ui.post(ui.button("估算审核用量"))["estimate"]
        assert estimate["calls"] == 1 and len(ui.model.calls) == calls
        ui.layout("planning-smart-" + kind)
        job = ui.post(ui.button("开始审核 2 条"))["job"]
        assert job["kind"] == "plan-review-" + kind and model in ui.confirmations[-1]
        (request,) = ui.model.calls[calls:]
        assert request["model"] == model
        payload = json.loads(request["messages"][-1]["content"])
        assert {row["plan"]["entity"] for row in payload["plans"]} == set(names)
        records = {r["entity"]: r for r in ui.records()}
        assert records[LOCKED] == before[LOCKED]
        for name, status in zip(names, ("approved", "pending")):
            assert records[name]["status"] == status
            assert records[name]["id"] == before[name]["id"]
            assert records[name]["rules"] == before[name]["rules"]
            assert records[name]["model"] == "legacy"
            assert records[name]["review"]["model"] == model
        expect(
            page.locator("article.entry").filter(has_text=names[1] + " · ")
        ).to_contain_text("需人工核对")

    ui.button("逐章分析").click()
    ui.button("任务通知").click()
    page.get_by_role("link", name="查看规划审核").first.click()
    expect(ui.field("规划审核方式")).to_be_visible()
    expect(ui.button("术语审定")).to_have_attribute("aria-pressed", "true")
    print(
        "PASS smart review uses independent models, checks saved proposals and retains early rules for review"
    )


class FullReviewer(PlanningModel):
    def proposal(self, body):
        if body["messages"][-1]["role"] == "user":
            return self.query(body, "read_passage", {"chapter": 3, "paragraph": 2})
        vote = {
            "index": 0,
            "decision": "approve",
            "reason": "前文已出现名称，译名未透露复活机制。",
            "evidence": [0],
        }
        if self.path.startswith("/text/"):
            vote.update(
                decision="revise",
                reason="按揭露章节区分身份指令。",
                rules=[
                    {"start": 3, "end": 3, "instruction": "只用姓名。"},
                    {"start": 4, "instruction": "可明确精灵身份。"},
                ],
            )
        return {"reviews": [vote]}


def full(ui):
    """Resolve the two formerly flagged suggestions using evidence across chapters."""
    ui.model.RequestHandlerClass = FullReviewer
    page = ui.page
    for name, model, result in (
        ("不死", "default-art", "AI 已确认"),
        ("艾薇儿", TEXT_MODEL, "AI 已修正并确认"),
    ):
        if name == "艾薇儿":
            ui.button("人物全局分析").click()
            page.locator("summary").filter(has_text="批量审核").click()
        ui.field("规划审核方式").select_option("full")
        expect(ui.field("规划审核模型")).to_have_value(model)
        page.get_by_role("checkbox", name=re.compile("^选择规划 " + name)).check()
        calls = len(ui.model.calls)
        estimate = ui.post(ui.button("估算审核用量"))["estimate"]
        assert estimate["calls"] == 1 and estimate["max_calls"] >= 2
        ui.post(ui.button("开始审核 1 条"))
        assert "全自动审核" in ui.confirmations[-1]
        first, followup = ui.model.calls[calls:]
        assert first["model"] == followup["model"] == model
        assert "禁忌之力" in followup["messages"][-1]["content"]
        ui.field("规划状态").select_option("approved")
        ui.field("搜索规划").fill(name)
        record = page.locator("article.entry").filter(has_text=name + " · ")
        expect(record).to_contain_text(result)
        record.locator("summary").filter(has_text="原文依据").click()
        expect(record.get_by_text("审核引用", exact=False).first).to_be_visible()
        if name == "不死":
            expect(record).to_contain_text("Immortality")
            expect(record).to_contain_text("未透露复活机制")
        else:
            expect(record.get_by_text("只用姓名。")).to_be_visible()
            expect(record.get_by_text("可明确精灵身份。")).to_be_visible()
            record.locator("summary").filter(has_text="历史版本").click()
            expect(
                record.get_by_text("保留原文称谓。", exact=False).first
            ).to_be_visible()
            expect(
                record.get_by_text("涉及提前用词", exact=False).first
            ).to_be_visible()
            ui.layout("planning-revised")
    print(
        "PASS full review checks earlier text, confirms an early name and revises character rules with history"
    )


def review_request(ui, title):
    # Opening the history or following progress can send concurrent POSTs.
    with ui.page.expect_response(
        lambda r: (
            r.url == ui.api + "/planning"
            and r.request.method == "POST"
            and r.request.post_data_json["action"] != "review-history"
        )
    ) as event:
        ui.button(title).click()
    response = event.value
    assert response.ok, response.text()
    return response.json()


def undo(ui):
    page = ui.page
    page.reload()
    expect(ui.field("规划状态")).to_have_value("approved")
    ui.field("规划状态").select_option("pending")
    page.locator("summary").filter(has_text="批量审核").click()
    page.locator("summary").filter(has_text="审核记录").click()
    batches = ui.field("规划审核批次")
    history = page.locator("details.review-history")
    expect(history).to_contain_text("修正后确认 1 条")
    ui.button("查看审核理由").click()
    expect(history).to_contain_text("按揭露章节区分身份指令。")
    ui.layout("planning-history")
    restored = review_request(ui, "撤销整批")["items"]
    person = next(r for r in restored if r["entity"] == "艾薇儿")
    assert person["status"] == "pending" and person["review"]["mode"] == "smart"
    assert "提前用词" in person["review"]["reason"]
    assert person["rules"][0]["instruction"] == "保留原文称谓。"
    expect(history.get_by_text("已撤销", exact=True)).to_be_visible()
    old = batches.locator("option").filter(has_text="手动批量 · 21 条")
    batches.select_option(old.get_attribute("value"))
    restored = review_request(ui, "撤销整批")["items"]
    guards = [r for r in restored if r["entity"].startswith("雾港守卫")]
    assert len(guards) == 21 and all(r["status"] == "pending" for r in guards)
    assert next(r for r in restored if r["entity"] == "不死")["status"] == "approved"
    print(
        "PASS history shows reasons; undo restores prior review and rules and rolls back only the selected manual batch"
    )


class Interrupted(Reviewer):
    def proposal(self, body):
        votes = super().proposal(body)
        if len(votes["reviews"]) == 1:
            return {"reviews": []}
        votes["reviews"][0].update(decision="pending", reason="同名守卫，需核对。")
        return votes


def resume(ui):
    page = ui.page
    ui.model.RequestHandlerClass = Interrupted
    ui.field("规划审核方式").select_option("smart")
    for n in range(1, 5):
        page.get_by_role(
            "checkbox", name=re.compile(f"^选择规划 雾港守卫0{n} ")
        ).check()
    estimate = review_request(ui, "估算审核用量")["estimate"]
    assert estimate["calls"] == 2
    calls = len(ui.model.calls)
    job = review_request(ui, "开始审核 4 条")["job"]
    assert wait_for_job(page, ui.base, job)["state"] == "failed"
    first, failed = ui.model.calls[calls:]
    assert len(json.loads(first["messages"][-1]["content"])["plans"]) == 3
    page.reload()
    page.locator("summary").filter(has_text="批量审核").click()
    page.locator("summary").filter(has_text="审核记录").click()
    history = page.locator("details.review-history")
    expect(history).to_contain_text("已处理 3 / 4 条")
    expect(history).to_contain_text("需人工 1 条")
    ui.button("继续审核").click()
    ui.model.RequestHandlerClass = Reviewer
    estimate = review_request(ui, "估算审核用量")["estimate"]
    assert estimate["calls"] == estimate["total"] == 1
    ui.layout("planning-resume")
    ui.job(review_request(ui, "开始审核 1 条"))
    (retry,) = ui.model.calls[calls + 2 :]
    assert retry["messages"] == failed["messages"]
    expect(history).to_contain_text("已处理 4 / 4 条")
    rows = {r["entity"]: r for r in ui.records()}
    assert rows["雾港守卫01"]["review"]["reason"] == "同名守卫，需核对。"
    assert rows["雾港守卫04"]["status"] == "approved"
    assert rows["雾港守卫05"]["status"] == "pending"
    restored = review_request(ui, "撤销整批")["items"]
    for row in restored:
        if row["entity"].startswith("雾港守卫"):
            assert row["status"] == "pending" and not row["review"]
    print(
        "PASS resume after reload retries only the failed item and original + resumed decisions undo together"
    )


def run(page, root, base, model):
    ui = Planner(page, root, base, model)
    seed(ui.work)
    ui.open()
    manual(ui)
    smart(ui)
    full(ui)
    undo(ui)
    resume(ui)
    ui.check()


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
