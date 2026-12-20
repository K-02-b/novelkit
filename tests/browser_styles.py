"""Run with Playwright + Chromium. Uses an isolated workspace and a loopback model."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from urllib.parse import quote

from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

NOVEL = """Chapter One: Northbound
"No," she said.
"Then where are we going?"
"North. Don't look back."

Chapter Two: Between Stations
Down in the valley the city was still and the white lights flickered along the tracks.
Nothing had moved on the other side of the platform for hours.
"""
GUIDE = "对白使用自然缩写。停顿交给动作，省去重复解释。叙事视角贴近人物。"


def capture(page, name):
    folder = os.getenv("STYLE_SHOTS")
    if folder:
        page.screenshot(path=str(Path(folder) / (name + ".png")), full_page=True)


def run(page, root, base, model):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.set_default_timeout(5500)
    expect.set_options(timeout=5500)

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def sizes(name):
        for width in (320, 390, 768, 1024, 1360):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (width, name)
            if width in (390, 1360):
                capture(page, f"{name}-{width}")

    assert page.request.get(base + "/api/styles").status == 401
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
    page.get_by_role("link", name="文风参考库").click()
    expect(button("添加第一部参考书")).to_be_visible()
    sizes("empty")
    button("添加参考书").click()
    page.get_by_label("英文小说文件").set_input_files(
        {
            "name": "Between Stations.txt",
            "mimeType": "text/plain",
            "buffer": NOVEL.encode(),
        }
    )
    expect(page.locator(".style-pick")).to_have_count(2)
    button("悬疑").click()
    sizes("import")
    button("加入参考库").click()
    expect(page.locator(".style-row")).to_have_count(2)
    # Simulate a book from an earlier release and refresh it without any AI requests.
    manifest = next((root / "works" / ".styles").glob("*/book.json"))
    old = json.loads(manifest.read_text(encoding="utf-8"))
    for item in old["chapters"]:
        del item["tones"]
    manifest.write_text(json.dumps(old), encoding="utf-8")
    page.reload()
    expect(button("补充语气线索")).to_be_visible()
    sizes("legacy")
    # The button changes its label as soon as saving begins, before the write completes.
    with page.expect_response(lambda r: '/api/styles/' in r.url and r.request.method == 'POST') as saved:
        button("补充语气线索").click()
    assert saved.value.ok
    expect(button("补充语气线索")).to_have_count(0)
    updated = json.loads(manifest.read_text(encoding="utf-8"))
    assert all("tones" in item for item in updated["chapters"])
    assert not model.calls
    assert not list((root / "works").glob("*/style.json"))
    assert len(page.request.get(base + "/api/works").json()["works"]) == 2
    page.get_by_label("选取 Chapter One: Northbound").check()
    observation = "样本里使用了第三人称。"
    model.result = {"observations": observation, "guide": GUIDE, "tags": ["奇幻"]}
    button("AI 总结选中章节").click()
    expect(page.locator(".style-draft")).to_contain_text(GUIDE, timeout=12000)
    expect(page.locator(".style-draft")).to_contain_text("test-model")
    expect(page.locator(".style-draft")).to_contain_text(observation)
    page.locator(".style-draft summary").click()
    expect(page.locator(".style-draft details")).to_contain_text("缺少可识别的叙述段")
    assert len(model.calls) == 1
    sent = model.calls[0]["messages"][1]["content"]
    assert "North." in sent and "valley" not in sent
    assert not page.request.get(base + "/api/styles").json()["books"][0]["guide"]
    capture(page, "draft")
    button("填入说明并合并分类").click()
    expect(page.locator(".style-detail textarea")).to_have_value(GUIDE)
    page.locator(".style-detail textarea").fill(GUIDE + "保留反问。")
    button("保存参考书").click()
    expect(button("保存参考书")).to_be_disabled()
    expect(button("固定到作品")).to_be_enabled()
    sizes("library")
    # On a short phone screen Tab used to land behind the sticky footer.
    page.set_viewport_size({"width": 320, "height": 568})
    guide = page.locator(".style-detail textarea")
    guide.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - innerHeight + 45)")
    button("AI 总结选中章节").press("Tab")
    expect(guide).to_be_focused()
    assert guide.evaluate("""el => el.getBoundingClientRect().bottom <=
        document.querySelector('.style-apply').getBoundingClientRect().top""")
    expect(button("固定到作品")).to_be_in_viewport()
    assert page.evaluate("""[...document.querySelectorAll('.notice')].every(el =>
        el.getBoundingClientRect().bottom <= document.querySelector('.style-apply').getBoundingClientRect().top)""")
    page.set_viewport_size({"width": 1360, "height": 900})
    print(
        "PASS authenticated TXT import, selected sample only, editable AI draft and explicit save"
    )

    button("固定到作品").click()
    target = page.get_by_label("待译作品")
    expect(target).to_have_value("")
    expect(page.locator(".choose-work")).to_contain_text("Between Stations")
    target.select_option(label=BOOK)
    expect(page.locator(".style-pinned")).to_have_count(1)
    expect(target).to_have_value(BOOK)
    expect(page.get_by_label("本书启用")).to_be_checked()
    page.get_by_label("待译章节").select_option("2")
    button("奇幻").click()
    expect(page.locator(".style-live .style-hit")).to_contain_text("固定章节")
    page.locator(".style-live summary").click()
    expect(page.locator(".style-block")).to_contain_text("保留反问")
    expect(page.locator(".style-block")).not_to_contain_text("North.")
    page.get_by_label("同时向模型发送英文短片段").check()
    expect(page.locator(".style-block")).to_contain_text("North.")
    button("保存作品设置").click()
    expect(button("保存作品设置")).to_be_disabled()
    assert (root / "works" / BOOK / "style.json").exists()
    assert not (root / "works" / "第二本" / "style.json").exists()
    sizes("work")
    print("PASS pins, user-controlled excerpt sharing, profile preview and per-work persistence")

    button("参考书库").click()
    button("添加参考书").click()
    button("已有译文").click()
    page.get_by_label("来源作品").select_option("第二本")
    expect(page.locator(".style-pick")).to_have_count(2)
    page.locator(".style-pick").last.click()
    page.locator("dialog").get_by_role("button", name="奇幻").click()
    button("加入参考库").click()
    expect(page.locator(".style-book")).to_have_count(2)
    page.get_by_label("按来源筛选").select_option("translation")
    expect(page.locator(".style-book")).to_have_count(1)
    page.get_by_label("按来源筛选").select_option("")
    page.get_by_label("按分类筛选").select_option("悬疑")
    expect(page.locator(".style-book")).to_have_count(1)
    assert len(model.calls) == 1
    page.goto(base + "/#/styles?work=" + quote(BOOK, safe="") + "&chapter=2")
    expect(page.locator(".style-hit")).to_have_count(2)
    expect(page.locator(".style-hit").last).to_contain_text("已有译文")
    page.get_by_label("自动匹配来源").select_option("original")
    expect(page.locator(".style-hit")).to_have_count(1)
    page.get_by_label("自动匹配来源").select_option("both")
    expect(page.locator(".style-hit")).to_have_count(2)
    print("PASS translated snapshots, genre filtering, mixed source matching, five viewport widths")

    page.get_by_role("link", name="中英对照", exact=True).click()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "2")
    button("翻译选项").click()
    page.get_by_label("检索范围").select_option("past")
    page.get_by_label("模型提名关键词").uncheck()
    button("完成").click()
    model.result = {"translated_content": "The door opened.\nLeaves fell.\nThe door opened again."}
    button("翻译本章").click()
    button("开始翻译").click()
    expect(button("任务通知")).to_have_attribute("title", "任务通知 · 已完成（未读）", timeout=20000)
    button("任务通知").click()
    expect(page.locator(".job-entry").first.get_by_role("status")).to_have_text("已完成")
    button("关闭任务通知").click()
    assert len(model.calls) == 2
    sent = model.calls[-1]["messages"][1]["content"]
    assert observation not in sent
    assert GUIDE in sent and "North." in sent and "已有译文" not in sent and "已选译文" in sent
    assert (root / "works" / BOOK / "2_translated.txt").is_file()
    page.get_by_role("link", name="文风参考", exact=True).click()
    expect(page.locator(".style-hit")).to_have_count(2)
    expect(page.get_by_label("待译作品")).to_have_value(BOOK)
    expect(page.get_by_label("待译章节")).to_have_value("2")
    button("参考书库").click()
    expect(page.locator(".style-book")).to_have_count(2)
    button("移除").click()
    expect(page.locator(".style-book")).to_have_count(1)
    assert any((root / "works" / ".trash").glob("style-*"))
    button("移除").click()
    expect(button("添加第一部参考书")).to_be_visible()
    button("作品参考").click()
    expect(page.locator(".style-pinned")).to_contain_text("参考书已移除")
    page.locator(".style-pinned button").click()
    page.get_by_label("作品分类").fill("")
    page.get_by_label("本书启用").uncheck()
    button("保存并返回第 2 章").click()
    expect(page.locator(".style-link")).to_contain_text("未启用")
    assert not errors, errors
    print("PASS style injection through real CLI, independent RAG controls, deletion to trash")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        page = browser.new_page()
        try:
            run(page, *installation)
        except Exception:
            capture(page, "broken")
            print(page.locator("body").inner_text()[-850:])
            raise
        finally:
            browser.close()
