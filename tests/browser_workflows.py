"""Task-based checks for NovelKit's desktop and phone flows, entirely on loopback."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from urllib.parse import quote

from browser_styles import NOVEL
from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright


def first_visit(page, root, base, model):
    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    page.set_default_timeout(6000)
    rejected = page.request.post(base + "/api/import/sample", data={})
    assert rejected.status == 401 and rejected.headers.get("connection") == "close"
    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    sample = button("导入示例《云海来信》")
    expect(sample).to_be_visible()
    assert not (root / "works/云海来信").exists()
    if folder := os.getenv("WORKFLOW_SHOTS"):
        page.screenshot(path=str(Path(folder) / "empty.png"))
    sample.click()
    expect(page.locator(".parallel")).to_have_count(4)
    expect(page.locator(".chapter-nav .next-pending")).to_contain_text("第 2 章")
    chapter = root / "works/云海来信/1_translated.txt"
    assert (
        chapter.read_bytes()
        == (root / "docs/examples/云海来信/1_translated.txt").read_bytes()
    )
    chapter.write_text("My edit.", encoding="utf-8")
    repeat = page.request.post(
        base + "/api/import/sample",
        data={},
        headers={"Content-Type": "application/json"},
    )
    assert repeat.status == 409, (repeat.status, repeat.text()[:256])
    assert chapter.read_bytes() == b"My edit."
    assert not list((root / "works").glob(".sample-*"))
    assert not model.calls
    page.close()
    print(
        "PASS empty shelf to sample reader, explicit local import, no overwrite and no model call"
    )


def run(page, root, base, model):
    page.set_default_timeout(6000)
    expect.set_options(timeout=6000)
    errors, confirms = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        confirms.append(dialog.message)
        dialog.accept()

    page.on("dialog", confirm)
    work = root / "works" / BOOK
    api = base + "/api/works/" + quote(BOOK, safe="")
    chapter = work / "1_translated.txt"
    # Equal lengths, repeated sentences and CRLF. Updating the wrong instance is observable.
    original = b"The evening mist covered the harbour."
    raw = (original + b"\r\n\r\n") * 120
    chapter.write_bytes(raw)
    (work / "1_origin.txt").write_text("傍晚的雾笼罩了港口。\n" * 120, encoding="utf-8")
    for n in (8, 16, 99, 101, 202, 1000, 1024):
        (work / f"{n}_origin.txt").write_text(f"第{n}章。\n起雾了。", encoding="utf-8")
    (work / "9_translated.txt").write_text("Orphan.", encoding="utf-8")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def row(n):
        return page.locator(f'.parallel[data-row="{n}"]')

    def visible(target):
        expect(target).to_be_visible()
        expect(target).to_be_in_viewport(ratio=0.98)
        assert target.evaluate("""el => {
            const r = el.getBoundingClientRect()
            return el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2))
        }"""), target

    def layout(name, check=None):
        for width in (320, 390, 768, 1024, 1360):
            page.set_viewport_size({"width": width, "height": 812})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            ), (name, width)
            assert page.evaluate("""Array.from(document.querySelectorAll('dialog[open]'))
                   .every(d => d.scrollWidth <= d.clientWidth + 1)"""), (
                name,
                width,
                "dialog",
            )
            assert page.evaluate("""Array.from(document.querySelectorAll('.chapter-nav button, .reader-dock button'))
                   .every(d => d.scrollWidth <= d.clientWidth + 1)"""), (
                name,
                width,
                "text",
            )
            if check:
                check(width)
            if width in (320, 390, 1360) and (folder := os.getenv("WORKFLOW_SHOTS")):
                page.screenshot(path=str(Path(folder) / f"{name}-{width}.png"))

    def in_chapter(number):
        expect(page.locator(".chapter-picker")).to_have_attribute(
            "data-chapter", str(number)
        )

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    button("已有译文的作品").click()
    entry = page.locator(".work").filter(has_text=BOOK)
    expect(entry).to_contain_text("校稿 · 简介")
    button("还有待译章节的作品").click()
    expect(entry).to_contain_text("待译 · 第 2 章")
    entry.locator(".book-title").click()
    in_chapter(0)
    page.locator(".chapter-picker").click()
    search = page.get_by_role("searchbox", name="查找章节")
    expect(search).to_be_focused()
    button("待翻译 8").click()
    expect(page.locator(".directory-list")).not_to_contain_text("缺原文")
    expect(page.locator(".directory-list button")).to_have_count(8)
    search.fill("１０２４")
    expect(page.locator(".directory-list button")).to_have_count(1)
    layout("directory")
    search.press("Enter")
    in_chapter(1024)
    expect(button("翻译本章")).to_be_visible()
    expect(button("精修整章")).not_to_be_visible()
    expect(page.locator(".passage.en")).to_have_count(0)
    expect(page.locator(".chapter-nav")).to_contain_text("待译 · 第 2 章")
    layout("pending", lambda _: visible(button("翻译本章")))
    page.locator(".chapter-nav .next-pending").click()
    in_chapter(2)
    page.locator(".chapter-picker").click()
    expect(button("待翻译 8")).to_have_attribute("aria-pressed", "true")
    page.locator(".chapter-filters").get_by_role("button", name="全部").click()
    search.fill("1")
    search.press("Enter")
    in_chapter(1)
    expect(page.locator(".parallel")).to_have_count(120)
    expect(page.locator(".actions .primary").first).to_have_text("选择段落")
    expect(button("重新翻译本章")).not_to_be_visible()
    expect(button("删除本章")).not_to_be_visible()
    layout("review")
    print(
        "PASS workflow filters, directory search, intro, orphan, skipped and four-digit chapters"
    )

    page.set_viewport_size({"width": 390, "height": 812})
    button("查找本章").click()
    query = page.get_by_role("searchbox", name="本章搜索")
    expect(query).to_be_focused()
    query.fill("harbour")
    query.press("ArrowUp")
    expect(row(120).locator("mark.current")).to_have_count(1)
    visible(query)
    query.press("Escape")
    button("查找本章").click()

    def center(n):
        row(n).evaluate("el => el.scrollIntoView({block:'center'})")

    center(83)
    for label in ("译文", "原文", "对照", "放大字号", "缩小字号"):
        button(label).click()
        expect(row(83)).to_be_in_viewport()
    row(83).evaluate(
        "el => window.scrollBy(0, el.getBoundingClientRect().bottom - innerHeight + 8)"
    )
    row(83).locator(".pick").click()
    expect(page.locator(".pick-tools")).to_be_visible()
    assert row(83).evaluate("""el => el.getBoundingClientRect().bottom <=
        document.querySelector('.pick-tools').getBoundingClientRect().top""")
    page.keyboard.press("Escape")
    center(83)
    before = page.evaluate("scrollY")
    row(83).locator(".pick").click()
    expect(page.locator(".pick-meta")).to_contain_text("已选 1 段")
    assert abs(before - page.evaluate("scrollY")) < 25
    row(84).locator(".pick").click()
    expect(button("手改译文")).not_to_be_visible()
    visible(button("精修选中 2 段"))
    page.keyboard.press("Escape")
    expect(page.locator(".reader-dock")).to_have_count(0)
    row(83).locator(".pick").click()

    def dock_check(width):
        center(83)
        for control in ["手改译文", "局部重译", "精修选中 1 段", "退出段落选择"]:
            visible(button(control))
        expect(row(83)).to_be_in_viewport(ratio=0.99)

    layout("selected", dock_check)
    page.set_viewport_size({"width": 390, "height": 812})
    center(83)
    old_y = row(83).bounding_box()["y"]
    button("手改译文").click()
    area = page.get_by_label("本段译文")
    expect(area).to_be_focused()
    replacement = "The dusk fog settled over the docks."
    area.fill(replacement)
    layout("edit-row")
    page.set_viewport_size({"width": 390, "height": 812})
    area.press("Control+s")
    expect(row(83).locator(".en p")).to_have_text(replacement)
    assert chapter.read_bytes() == (
        original + b"\r\n\r\n"
    ) * 82 + replacement.encode() + (b"\r\n\r\n" + (original + b"\r\n\r\n") * 37)
    assert abs(row(83).bounding_box()["y"] - old_y) < 30
    assert not model.calls
    visible(button("对比原译"))
    button("对比原译").click()
    expect(row(83).locator(".old-text")).to_contain_text(original.decode())
    expect(row(83)).to_be_in_viewport()
    layout("compare", lambda _: visible(button("下一处变化")))
    button("结束对比").click()
    assert not confirms, confirms
    print(
        "PASS phone search, one-tap selection, accessible floating controls, local editing and comparison"
    )

    page.set_viewport_size({"width": 390, "height": 812})
    center(45)
    row(45).locator(".pick").click()
    button("精修选中 1 段").click()
    expect(page.locator("dialog[open]")).to_contain_text("API Key")
    expect(row(45).locator("input")).to_be_checked()
    assert not confirms
    page.get_by_label("API 地址").fill(f"http://127.0.0.1:{model.server_port}/v1")
    page.get_by_label("模型 ID").fill("test-model")
    page.locator("input[type=password]").fill("test-key")
    button("保存模型配置").click()
    expect(page.locator("dialog[open]")).to_have_count(0)
    assert not model.calls
    expect(row(45).locator("input")).to_be_checked()
    expect(row(45)).to_be_in_viewport()
    visible(button("精修选中 1 段"))
    button("设置校稿选项").click()
    page.get_by_label("跨章检索").uncheck()
    button("完成").click()
    row(46).locator(".pick").click()
    model.result = {
        "revisions": [
            {"row": n, "text": f"The fog rolled across pier {n}.", "reason": "节奏"}
            for n in (45, 46)
        ]
    }
    model.release.clear()
    button("精修选中 2 段").click()
    refine = page.get_by_role("dialog")
    expect(refine).to_contain_text("2 段")
    expect(refine.get_by_label("本次精修意见")).to_be_editable()
    assert not model.calls
    button("开始精修").click()
    visible(button("查看进度"))
    assert model.started.wait(15)
    assert not confirms, confirms
    position = page.evaluate("scrollY")
    button("查看进度").click()
    progress = page.get_by_role("dialog", name="最近任务")
    expect(progress.locator(".job-entry").first.get_by_role("status")).to_have_text("进行中")
    model.release.set()
    expect(progress.locator(".job-entry").first.get_by_role("status")).to_have_text("已完成", timeout=20000)
    page.keyboard.press("Escape")
    expect(progress).not_to_be_visible()
    assert abs(page.evaluate("scrollY") - position) < 50
    expect(row(45).locator(".en p")).to_have_text("The fog rolled across pier 45.")
    expect(page.locator(".change-tools")).to_contain_text("2 行变化")
    button("下一处变化").click()
    expect(row(45)).to_be_in_viewport()
    button("下一处变化").click()
    expect(row(46)).to_be_in_viewport()
    expect(page.locator(".change-tools")).to_contain_text("2 / 2")
    button("结束对比").click()
    print(
        "PASS in-place model setup preserves selection, explicit submit, local job and change navigation"
    )

    center(82)
    # Select only the two characters. A normal copy must still copy the selection.
    row(82).locator(".zh p").evaluate("""p => {
        const range = document.createRange()
        const text = Array.from(p.childNodes).find(
            node => node.nodeType === Node.TEXT_NODE && node.textContent.startsWith("傍晚"))
        range.setStart(text,0)
        range.setEnd(text,2)
        const selection = window.getSelection()
        selection.removeAllRanges()
        selection.addRange(range)
    }""")
    expect(page.locator(".term-tools")).to_contain_text("傍晚")
    page.keyboard.press("Control+c")
    assert page.evaluate("navigator.clipboard.readText()") == "傍晚"
    visible(button("指定术语"))
    button("指定术语").click()
    expect(page.get_by_label("原词", exact=True)).to_have_value("傍晚")
    expect(page.get_by_label("登记章节")).to_have_value("1")
    page.locator("dialog[open] textarea").fill("evening")
    button("保存词条").click()
    expect(row(82).locator(".zh .term")).to_have_text("傍晚")
    expect(row(82).locator(".en .term")).to_have_text("evening")
    expect(row(82)).to_be_in_viewport()
    print(
        "PASS Chinese text selection, unmodified clipboard and in-place terminology entry"
    )

    calls = len(model.calls)
    center(73)
    row(73).locator(".pick").click()
    old_y = row(73).bounding_box()["y"]
    button("设置校稿选项").click()
    button("配置文风参考").click()
    expect(page.get_by_label("待译作品")).to_have_value(BOOK)
    button("上传英文小说").click()
    page.get_by_label("英文小说文件").set_input_files(
        {"name": "Northbound.txt", "mimeType": "text/plain", "buffer": NOVEL.encode()}
    )
    expect(page.locator(".style-pick")).to_have_count(2)
    page.get_by_role("dialog").get_by_role("button", name="悬疑").click()
    button("加入参考库").click()
    expect(button("按分类匹配")).to_be_enabled()
    button("按分类匹配").click()
    expect(page.get_by_label("本书启用")).to_be_checked()
    expect(page.get_by_label("待译作品")).to_have_value(BOOK)
    expect(page.get_by_label("待译章节")).to_have_value("1")
    expect(page.get_by_label("作品分类")).to_have_value("悬疑")
    expect(page.locator(".style-live")).to_contain_text("Northbound")
    assert not (work / "style.json").exists()
    button("保存并返回第 1 章").click()
    in_chapter(1)
    expect(page.locator(".style-link")).to_contain_text("章")
    expect(row(73).locator("input")).to_be_checked()
    expect(row(73)).to_be_in_viewport()
    assert abs(row(73).bounding_box()["y"] - old_y) < 32
    assert len(model.calls) == calls
    assert not (root / "works" / "第二本" / "style.json").exists()
    button("退出段落选择").click()
    print(
        "PASS configure a new reference from mid-chapter and restore reading position and selection"
    )

    button("更多操作").click()
    page.get_by_role("link", name="将本章译文加入参考库").click()
    expect(page.get_by_label("来源作品")).to_have_value(BOOK)
    expect(page.locator(".style-pick input:checked")).to_have_count(1)
    expect(
        page.locator(".style-pick").filter(has_text="第 1 章").locator("input")
    ).to_be_checked()
    expect(page.get_by_role("dialog").get_by_label("参考书名")).to_have_value(
        BOOK + " · 第 1 章译文"
    )
    page.get_by_role("dialog").get_by_role("button", name="悬疑").click()
    button("加入参考库").click()
    expect(page.locator(".style-detail")).to_contain_text("已有译文")
    expect(page.locator(".style-book")).to_have_count(2)
    assert len(model.calls) == calls
    page.get_by_role("link", name="返回《" + BOOK + "》第 1 章").click()
    in_chapter(1)
    button("译文").click()
    button("下一章").first.click()
    in_chapter(2)
    expect(page.locator(".zh").first).to_be_visible()
    expect(page.locator(".gap")).to_have_count(0)
    page.evaluate("window.scrollTo(0,0)")
    page.get_by_role("link", name="文风参考", exact=True).click()
    expect(page.locator(".style-hit")).to_have_count(2)
    expect(page.locator(".style-live")).to_contain_text("已有译文")
    page.get_by_label("本书启用").uncheck()
    button("保存并返回第 2 章").click()
    in_chapter(2)
    expect(page.locator(".style-link")).to_contain_text("未启用")
    assert not page.request.get(api + "/style").json()["settings"]["enabled"]
    print(
        "PASS preselected reviewed chapter, mixed sources, opt out and source-only reading"
    )

    page.goto(base + "/#/overview")
    expect(page.locator(".work").first).to_contain_text(BOOK)
    expect(entry.locator(".resume")).to_contain_text("继续 · 第 2 章")
    assert page.locator(".notice.success").count() <= 1
    layout("resume")
    entry.locator(".resume").click()
    in_chapter(2)
    button("上一章").first.click()
    in_chapter(1)
    button("对照").click()
    center(65)
    row(65).locator(".pick").click()
    button("手改译文").click()
    area.fill("A revision I want to keep.")
    saved = chapter.read_bytes()
    chapter.write_bytes(saved + b"\r\nFrom another window.\r\n")
    button("保存本段").click()
    expect(page.locator(".row-editor [role=alert]")).to_contain_text("已变更")
    expect(area).to_have_value("A revision I want to keep.")
    button("复制草稿").click()
    expect(button("已复制")).to_be_visible()
    assert (
        page.evaluate("navigator.clipboard.readText()") == "A revision I want to keep."
    )
    assert chapter.read_bytes() == saved + b"\r\nFrom another window.\r\n"
    button("取消").click()
    assert "放弃本段" in confirms[-1]
    page.goto(base + "/#/import")
    page.get_by_label("选择 EPUB 文件").set_input_files(root / "倒序.epub")
    expect(page.locator(".scan-row input:checked")).to_have_count(2)
    page.get_by_label("作品名称").fill(BOOK)
    expect(page.get_by_role("alert")).to_contain_text("将覆盖 2 章原文")
    expect(button("确认导入")).to_be_disabled()
    button("从第 1025 章续接，不导入简介").click()
    expect(page.get_by_label("正文起始章号")).to_have_value("1025")
    expect(button("确认导入")).to_be_enabled()
    layout("append")
    button("确认导入").click()
    in_chapter(1025)
    assert (work / "1026_origin.txt").is_file()
    assert (work / "1_origin.txt").read_text(
        encoding="utf-8"
    ) == "傍晚的雾笼罩了港口。\n" * 120
    print(
        "PASS resume, recover a stale row draft, preview EPUB overlaps and safely append"
    )

    assert not errors, errors


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        page = browser.new_page(permissions=["clipboard-read", "clipboard-write"])
        try:
            with fixture(empty=True) as fresh:
                first_visit(
                    browser.new_page(viewport={"width": 390, "height": 844}), *fresh
                )
            run(page, *installation)
        except Exception:
            if folder := os.getenv("WORKFLOW_SHOTS"):
                page.screenshot(path=str(Path(folder) / "failed.png"))
            raise
        finally:
            browser.close()
