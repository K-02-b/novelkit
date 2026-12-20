"""End-to-end story memory checks with a temporary panel and loopback model."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import expect, sync_playwright

from browser_continuity import wait_for_job
from browser_webpanel import BOOK, TOKEN, fixture

ORIGINAL = "灯塔熄灭了。\n林舟是阿九的哥哥。\n阿九是渡船的船长。"
KINSHIP = "林舟与阿九是兄妹"
IDENTITY = "渡船船长，负责指挥船员"
SHOTS = os.getenv("WORKFLOW_SHOTS")


def run(page, root, base, model):
    work = root / "works" / BOOK
    api = base + "/api/works/" + quote(BOOK, safe="")
    reader = base + "/#/work/" + quote(BOOK, safe="") + "/reader/"
    original = work / "1_origin.txt"
    original.write_text(ORIGINAL, encoding="utf-8")
    (work / "1_translated.txt").write_text(
        "The beacon went out.\nLin Zhou was Ajiu's brother.\nAjiu was the ferry captain.",
        encoding="utf-8",
    )
    (work / "2_origin.txt").write_text("林舟帮阿九收好缆绳。", encoding="utf-8")
    (work / "3_origin.txt").write_text("林舟抬头望向阿九。", encoding="utf-8")
    errors, confirmations = [], []
    page.set_default_timeout(8000)
    expect.set_options(timeout=8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on("dialog", confirm)
    panel = page.locator("dialog.continuity[open]")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def section(key):
        panel.get_by_label("剧情记忆功能").select_option(key)

    def layouts(name):
        for width in (320, 390, 1360):
            page.set_viewport_size({"width": width, "height": 840})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for box in (panel, panel.locator(".continuity-body")):
                assert box.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), (
                    name, width, box,
                )
            if SHOTS and width != 320:
                page.screenshot(path=str(Path(SHOTS) / f"story-{name}-{width}.png"))

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    assert page.request.post(
        base + "/api/settings/credentials",
        data={
            "API_BASE_URL": f"http://127.0.0.1:{model.server_port}/v1",
            "API_MODEL": "test-model",
            "API_KEY": "test-key",
        },
    ).ok
    page.goto(reader + "1")
    expect(page.locator(".parallel")).to_have_count(3)
    button("记忆与校对").click()
    button("剧情记忆").click()
    panel.get_by_label("分析范围").select_option("current")
    button("估算用量").click()
    expect(panel).to_contain_text("待分析 1 / 1 章")
    expect(panel).to_contain_text("预计 1 次请求")
    layouts("estimate")
    assert not model.calls
    model.result = {
        "facts": [
            {
                "kind": "relationship", "subject": "林舟", "object": "阿九",
                "paragraph": 2, "quote": "林舟是阿九的哥哥。", "value": KINSHIP,
            },
            {
                "kind": "identity", "subject": "阿九", "paragraph": 3,
                "quote": "阿九是渡船的船长。", "value": IDENTITY,
            },
            {
                "kind": "identity", "subject": "阿九", "paragraph": 3,
                "quote": "阿九是公主。", "value": "无依据的身份",
            },
        ]
    }
    with page.expect_response(api + "/observer") as response:
        button("开始分析 1 章").click()
    state = wait_for_job(page, base, response.value.json()["job"])
    assert state["state"] == "done", state
    assert "可能产生费用" in confirmations[-1]
    assert len(model.calls) == 1
    source = json.loads(model.calls[0]["messages"][-1]["content"])
    assert list(source.values()) == ORIGINAL.splitlines()
    assert "The beacon" not in str(model.calls[0])
    assert page.request.get(api + "/chapter/2").json()["insights"]["facts"] == 0
    print("PASS estimate runs offline, confirmed job sends selected source only, drafts excluded")

    section("queue")
    expect(panel).to_contain_text(KINSHIP)
    expect(panel).to_contain_text(IDENTITY)
    expect(panel).not_to_contain_text("无依据的身份")
    layouts("drafts")
    expect(button("确认所选")).not_to_be_visible()
    expect(button("确认使用")).to_have_count(2)
    panel.get_by_label("全选当前页").check()
    expect(button("确认使用")).to_have_count(0)
    with page.expect_response(api + "/story") as response:
        button("确认所选").click()
    assert [item["status"] for item in response.value.json()["items"]] == [
        "approved", "approved",
    ]
    section("timeline")
    panel.get_by_label("时间线显示").select_option("graph")
    expect(panel.locator(".network")).to_contain_text(KINSHIP)
    layouts("graph")
    panel.locator(".network .node .inline").click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("林舟是阿九的哥哥")
    print("PASS batch approval, relationship graph, jump to aligned source paragraph")

    page.goto(reader + "2")
    expect(page.locator(".parallel")).to_have_count(1)
    button("记忆与校对").click()
    button("检索预览").click()
    expect(panel).to_contain_text("2 条剧情记忆")
    expect(panel).to_contain_text(IDENTITY)
    expect(panel).to_contain_text(KINSHIP)
    button("关闭记忆与校对").click()
    button("翻译选项").click()
    expect(page.get_by_label("整章翻译后自动提取剧情记忆")).not_to_be_checked()
    page.get_by_label("跨章检索 RAG").uncheck()
    button("关闭翻译选项").click()
    model.result = {"translated_content": ["Lin Zhou helped Ajiu stow the rope."]}
    with page.expect_response(api + "/translate") as response:
        button("翻译本章").click()
        button("开始翻译").click()
    state = wait_for_job(page, base, response.value.json()["job"])
    assert state["state"] == "done", state
    assert len(model.calls) == 2
    prompt = model.calls[-1]["messages"][-1]["content"]
    assert KINSHIP in prompt and IDENTITY in prompt and "无依据的身份" not in prompt
    expect(page.locator(".parallel .en")).to_contain_text("stow the rope")
    print("PASS retrieval preview and translation prompt include approved facts without extra calls")

    original.write_text(ORIGINAL.replace("哥哥", "弟弟"), encoding="utf-8")
    button("记忆与校对").click()
    button("检索预览").click()
    expect(panel).to_contain_text("1 条剧情记忆")
    expect(panel).not_to_contain_text(KINSHIP)
    expect(panel).to_contain_text(IDENTITY)
    button("剧情记忆").click()
    section("audit")
    expect(panel).to_contain_text("原文依据已变化")
    layouts("stale")
    assert len(model.calls) == 2
    print("PASS changed evidence excluded in preview and flagged in offline review")

    panel.locator("details summary").filter(has_text="原文依据已变化").click()
    button("重新绑定原文").click()
    expect(panel).to_contain_text("引句与当前段落不符")
    button("引用整段").click()
    page.get_by_label("事实说明").fill("林舟与阿九是姐弟")
    page.get_by_label("角色获知章").fill("3")
    page.get_by_label("限定视角人物").fill("阿九")
    layouts("rebind")
    button("保存为待审核").click()
    expect(panel).to_contain_text("已保存草稿")
    button("确认使用").click()
    expect(panel).to_contain_text("已确认 1 条记录")
    section("timeline")
    page.get_by_label("查看章号").fill("3")
    expect(panel).not_to_contain_text("林舟与阿九是姐弟")
    page.get_by_label("本书翻译视角").fill("阿九")
    button("保存视角").click()
    expect(panel).to_contain_text("林舟与阿九是姐弟")
    page.get_by_label("查看章号").fill("2")
    expect(panel).not_to_contain_text("林舟与阿九是姐弟")
    assert page.request.get(api + "/chapter/2").json()["insights"]["facts"] == 1
    assert page.request.get(api + "/chapter/3").json()["insights"]["facts"] == 2
    print("PASS rebinding returns to review and restricts the relationship by chapter and viewpoint")

    section("preferences")
    expect(panel).to_contain_text("学习校稿偏好 · 已关闭")
    button("开启校稿学习").click()
    expect(panel).to_contain_text("学习校稿偏好 · 已开启")
    (work / "4_origin.txt").write_text("他冷笑。\n她冷笑。", encoding="utf-8")
    (work / "4_translated.txt").write_text("He sneered coldly.\nShe sneered coldly.", encoding="utf-8")
    version = page.request.get(api + "/text/4").json()["version"]
    changed = page.request.post(
        api + "/text/4",
        data={"side": "translated", "text": "He sneered.\nShe sneered.", "version": version},
    )
    assert changed.json()["changed"]
    button("刷新剧情记忆").click()
    expect(panel.locator("del")).to_have_text("sneered coldly")
    expect(button("确认使用")).to_be_visible()
    button("关闭校稿学习").click()
    expect(panel).to_contain_text("学习校稿偏好 · 已关闭")
    panel.locator("summary").filter(has_text="管理学习记录").click()
    button("清空学习记录").click()
    expect(panel).to_contain_text("已清空学习记录")
    expect(panel.locator("del")).to_have_text("sneered coldly")
    print("PASS repeated manual corrections produce an optional, local preference for review")

    section("queue")
    button("新增剧情记忆").click()
    panel.get_by_role("combobox", name="类别").select_option("event")
    panel.get_by_label("人物或设定名称").fill("林舟")
    button("引用整段").click()
    panel.get_by_label("事实说明").fill("林舟替阿九收起缆绳")
    button("保存为待审核").click()
    event = panel.locator("article").filter(has_text="林舟替阿九收起缆绳")
    expect(event).to_contain_text("林舟帮阿九收好缆绳")
    expect(event.get_by_text("更多操作", exact=True)).to_have_count(0)
    for width in (320, 390, 1360):
        page.set_viewport_size({"width": width, "height": 840})
        actions = event.locator(".draft-actions")
        expect(actions.locator("button")).to_have_text(["确认使用", "编辑", "忽略"])
        assert actions.evaluate("""el =>
            el.scrollWidth <= el.clientWidth + 1 &&
            new Set([...el.children].map(b => b.offsetTop)).size === 1"""), width
    event.get_by_role("button", name="编辑", exact=True).click()
    expect(panel.get_by_label("事实说明")).to_have_value("林舟替阿九收起缆绳")
    panel.get_by_role("button", name="取消", exact=True).click()
    event.get_by_role("button", name="忽略").click()
    expect(event).not_to_be_visible()
    panel.locator("summary").filter(has_text="搜索与筛选").click()
    panel.get_by_label("审核状态").select_option("rejected")
    event.get_by_role("button", name="移回待审核").click()
    expect(event).not_to_be_visible()
    panel.get_by_label("审核状态").select_option("pending")
    expect(event).to_be_visible()
    assert len(model.calls) == 2
    assert not errors, errors
    print("PASS original paragraph binding, manual event draft and reversible dismissal")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        page = browser.new_page()
        try:
            run(page, *installation)
        except Exception:
            if SHOTS:
                page.screenshot(path=str(Path(SHOTS) / "story-failed.png"))
            raise
        finally:
            browser.close()
