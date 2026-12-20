"""Offline panel integration test with Chromium, real CLI subprocesses and a local model.

Install requirements.txt plus playwright, then run python tests/browser_webpanel.py.
All writes happen in a temporary installation. No production credentials are loaded.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ebooklib import epub
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BOOK = "雾 港#1%"
TOKEN = "panel-browser-test"
START = """
from webpanel import server
import sys
server.AUTH_TOKEN = sys.argv[1]
httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.PanelHandler)
print(httpd.server_port, flush=True)
httpd.serve_forever()
"""


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        # A cancelled job closes its connection before the fixture is released.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(body)

    def do_GET(self):
        self.reply({"object": "list", "data": [{"id": "test-model", "object": "model"}]})

    def do_POST(self):
        server = self.server
        server.calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        server.started.set()
        server.release.wait(25)
        self.reply({
            "id": "test", "created": 1700000000, "model": "test-model",
            "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": json.dumps(server.result)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        })


def create_epub(path):
    book = epub.EpubBook()
    book.set_identifier("browser")
    book.set_title("Test")
    book.set_language("zh")
    docs = []
    for number in (2, 1):
        doc = epub.EpubHtml(title=f"第{number}章", file_name=f"c{number}.xhtml", lang="zh")
        doc.content = f"<h1>第{number}章</h1><p>一段测试文字。</p>"
        docs.append(doc)
        book.add_item(doc)
    book.spine = docs[::-1]
    book.toc = book.spine
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(str(path), book)


@contextlib.contextmanager
def fixture(*, empty=False):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name in ["scripts", "novelkit", "webpanel/static", "webpanel/services"]:
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "webpanel/server.py", root / "webpanel")
        (root / "config").mkdir()
        shutil.copy(ROOT / "config/prompt.txt", root / "config")
        (root / "config/glossary.json").write_text("{}", encoding="utf-8")
        shutil.copytree(ROOT / "docs/examples/云海来信", root / "docs/examples/云海来信")
        for name in ([] if empty else [BOOK, "第二本"]):
            work = root / "works" / name
            work.mkdir(parents=True)
            for n in [0, 1, 2]:
                (work / f"{n}_origin.txt").write_text(
                    f"{name}。门开了。\n风吹落了树叶。\n门又开了。", encoding="utf-8")
                if n != 2:
                    (work / f"{n}_translated.txt").write_bytes(
                        b"The door opened.\r\n\r\nThe wind scattered leaves.\r\nThe door opened.\r\n")
            (work / "glossary_0.json").write_text(
                json.dumps({"fixed_terms": {"树叶": "leaves"}}), encoding="utf-8")
        create_epub(root / "倒序.epub")
        env = os.environ.copy()
        for key in ("API_KEY", "API_MODEL", "API_BASE_URL", "API_PROTOCOL", "NOVELKIT_WORKSPACE", "PANEL_TOKEN"):
            env.pop(key, None)
        env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
        with ThreadingHTTPServer(("127.0.0.1", 0), FakeModel) as model:
            model.calls = []
            model.started = threading.Event()
            model.release = threading.Event()
            model.release.set()
            threading.Thread(target=model.serve_forever, daemon=True).start()
            server = subprocess.Popen([sys.executable, "-c", START, TOKEN], cwd=root, env=env,
                                      stdout=subprocess.PIPE, text=True)
            try:
                port = int(server.stdout.readline())
                yield root, f"http://127.0.0.1:{port}", model
            finally:
                model.release.set()
                server.terminate()
                server.wait(timeout=10)
                model.shutdown()


def run(page, root, base, model):
    from urllib.parse import quote

    work = root / "works" / BOOK
    chapter = work / "1_translated.txt"
    route = "/#/work/" + quote(BOOK, safe="")
    api = "/api/works/" + quote(BOOK, safe="")
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda d: d.accept())
    page.set_default_timeout(8000)
    expect.set_options(timeout=8000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def go(path, selector):
        page.goto(base + path)
        page.wait_for_selector(selector)

    bell = button("任务通知")
    notifications = page.get_by_role("dialog", name="最近任务")
    entries = notifications.locator(".job-entry")
    unread = entries.get_by_text("未读", exact=True)
    mark_one = button("标为已读")
    mark_all = button("全部已读")

    def expect_job(text, *, keep_open=False):
        # Neither starting nor completing a job should cover or resize the page.
        expect(bell).to_have_attribute("title", re.compile(text), timeout=20000)
        expect(notifications).not_to_be_visible()
        bell.click()
        expect(entries.first.get_by_role("status")).to_have_text(text)
        expect(entries.first.get_by_role("link", name="查看任务章节")).to_be_visible()
        if text == "进行中":
            expect(mark_one).not_to_be_visible()
        else:
            expect(mark_one).to_be_visible()
        if not keep_open:
            button("关闭任务通知").click()
            expect(notifications).not_to_be_visible()

    assert page.request.get(base + "/api/works").status == 401
    go("/", "input[name=token]")
    page.locator("input[name=token]").fill("bad")
    button("进入面板").click()
    expect(page.get_by_role("alert")).to_contain_text("不正确")
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    assert TOKEN not in page.url
    expect(page.locator(".topbar .task-bell")).to_be_visible()
    bell.press("Enter")
    expect(notifications).to_contain_text("暂无任务")
    expect(mark_all).not_to_be_visible()
    page.keyboard.press("Escape")
    expect(bell).to_be_focused()
    for action in ["refine", "retranslate"]:
        for invalid in [{"chapter": 1.2, "rows": [1]}, {"chapter": True, "rows": [1]},
                        {"chapter": 1, "rows": [0]}, {"chapter": 1, "rows": [True]}]:
            assert page.request.post(base + api + "/" + action, data=invalid).status == 400
    assert page.request.post(base + api + "/translate", data={"chapter": 1, "force": "false"}).status == 409
    assert not model.calls
    page.locator(".book-title").filter(has_text=BOOK).click()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "0")
    expect(page.locator(".passage.zh").first).to_contain_text(BOOK)
    button("下一章").first.click()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "1")
    expect(page.locator(".parallel")).to_have_count(3)
    assert "null" not in page.locator("body").inner_text()
    search = page.get_by_role("searchbox", name="本章搜索")
    search.fill("door")
    expect(page.locator("mark")).to_have_count(2)
    search.press("Enter")
    expect(page.locator("mark.current")).to_have_count(1)
    search.press("ArrowUp")
    expect(page.locator("mark").last).to_have_class("current")
    search.press("Escape")
    expect(page.locator("mark")).to_have_count(0)
    expect(page.locator(".en .term")).to_have_text("leaves")
    page.locator(".en .term").click()
    expect(page.get_by_role("tooltip")).to_contain_text("树叶")
    page.keyboard.press("Escape")
    button("复制英文").click()
    assert page.evaluate("navigator.clipboard.readText()") == (
        "The door opened.\n\nThe wind scattered leaves.\n\nThe door opened.\n")
    button("选择段落").click()
    page.get_by_label("选择第 1 行", exact=True).check()
    button("翻译选项").click()
    page.get_by_label("精修时忽略初稿").check()
    page.get_by_label("重建本章术语").check()
    page.get_by_label("跨章检索").uncheck()
    button("完成").click()
    go("/#/work/第二本/reader/1", ".parallel")
    expect(button("选择段落")).to_be_visible()
    button("翻译选项").click()
    expect(page.get_by_label("精修时忽略初稿")).not_to_be_checked()
    expect(page.get_by_label("重建本章术语")).not_to_be_checked()
    expect(page.get_by_label("跨章检索")).not_to_be_checked()
    button("完成").click()
    go(route, ".parallel")
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "1")
    pending = []
    late = page.request.get(base + api + "/chapter/2")
    page.route("**/chapter/2", lambda intercept: pending.append(intercept), times=1)
    with page.expect_request("**/chapter/2"):
        button("下一章").first.click()
    go("/#/work/第二本/reader/1", ".parallel")
    expect(page.locator(".passage.zh").first).to_contain_text("第二本")
    pending.pop().fulfill(response=late)
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "1")
    expect(page.locator(".passage.zh").first).to_contain_text("第二本")
    print("PASS login, navigation, Chinese book names, delayed reads, search, copy and selection isolation")

    go(route + "/glossary", "button.term-row")
    field = page.get_by_role("searchbox")
    field.press_sequentially("leav")
    expect(field).to_be_focused()
    expect(field).to_have_value("leav")
    page.locator("button.term-row").first.click()
    expect(page.get_by_label("原词", exact=True)).to_have_value("树叶")
    expect(page.locator("dialog textarea")).to_have_value("leaves")
    expect(page.get_by_label("登记章节")).to_have_value("0")
    page.locator("dialog textarea").fill("foliage")
    page.get_by_label("允许覆盖已有译法").check()
    button("保存词条").click()
    expect(page.locator("dialog")).to_have_count(0)
    field.fill("")
    expect(page.locator("button.term-row")).to_contain_text("foliage")
    go(route + "/reader/1", ".parallel")
    expect(page.locator(".zh .term.missing")).to_have_text("树叶")
    go("/#/global-glossary", ".term-list")
    button("新增词条").click()
    page.get_by_label("原词", exact=True).fill("石桥")
    page.locator("dialog textarea").fill("stone bridge")
    button("保存词条").click()
    expect(page.locator("button.term-row")).to_have_count(1)
    page.locator("button.term-row").click()
    newer = page.request.post(base + "/api/glossary/global/term", data={
        "term": "石桥", "translation": "arch bridge", "force": True})
    assert newer.ok
    button("删除词条").click()
    expect(page.locator("dialog .alert")).to_contain_text("已被修改")
    button("取消").click()
    expect(page.locator("button.term-row")).to_contain_text("arch bridge")
    page.locator("button.term-row").click()
    button("删除词条").click()
    expect(page.locator("button.term-row")).to_have_count(0)
    assert not (root / "works/global_glossary_tracker.json").exists()
    print("PASS glossary filter focus, edit, sense origin, missing rendering and global delete")

    go(route + "/reader/2", ".parallel")
    button("翻译本章").click()
    expect(page.locator(".actions dialog[open]")).to_contain_text("API Key")
    button("关闭模型配置").click()
    go("/#/settings", "input[type=password]")
    page.get_by_label("API 地址").fill(f"http://127.0.0.1:{model.server_port}/v1")
    page.get_by_label("模型 ID", exact=True).fill("test-model")
    page.locator("input[type=password]").fill("test-key")
    button("保存模型配置").click()
    expect(page.locator("input[type=password]")).to_have_value("")
    expect(button("验证连接")).to_be_enabled()
    button("验证连接").click()
    expect(page.locator(".notice").filter(has_text="服务可达")).to_be_visible()
    page.reload()
    expect(page.get_by_label("当前模型", exact=True)).to_have_value("test-model")
    expect(page.get_by_label("模型 ID", exact=True)).to_have_value("test-model")
    expect(page.get_by_label("模型 ID", exact=True)).not_to_be_visible()
    go(route + "/reader/2", ".parallel")
    button("翻译选项").click()
    page.locator(".prompts summary").click()
    prompt = page.get_by_label("补充提示词")
    prompt.fill("请保持过去时。")
    # Keep the draft visible on blur and on close until saving really succeeds.
    def fail_prompt(intercept):
        intercept.fulfill(status=500, json={"ok": False, "error": "模拟写入失败"})

    page.route("**/snippets", fail_prompt)
    button("完成").click()
    expect(page.locator("dialog[open] [role=alert]")).to_contain_text("模拟写入失败")
    expect(prompt).to_have_value("请保持过去时。")
    expect(prompt).to_be_editable()
    page.unroute("**/snippets", fail_prompt)
    button("完成").click()
    expect(page.locator("dialog[open]")).to_have_count(0)
    model.result = {"translated_content": "A new chapter."}
    model.release.clear()
    button("翻译本章").click()
    expect(page.get_by_label("本次翻译意见")).to_have_value("")
    button("开始翻译").click()
    expect_job("进行中")
    assert model.started.wait(12)
    assert model.calls[-1]["model"] == "test-model"
    assert "请保持过去时" in json.dumps(model.calls[-1], ensure_ascii=False)
    page.reload()
    expect_job("进行中")
    model.release.set()
    expect_job("已完成")
    # Merely opening and closing the panel does not acknowledge a notification.
    expect(bell).to_have_attribute("title", "任务通知 · 已完成（未读）")
    bell.click()
    expect(unread).to_have_count(1)
    mark_one.click()
    expect(mark_one).not_to_be_visible()
    expect(mark_all).to_be_disabled()
    expect(entries.first.get_by_text("已读", exact=True)).to_be_visible()
    expect(entries.first.locator("pre")).to_be_visible()
    button("关闭任务通知").click()
    expect(bell).to_have_attribute("title", "任务通知")
    expect(page.locator(".en p").first).to_have_text("A new chapter.")
    expect(button("选择段落")).to_be_visible()
    expect(button("重新翻译本章")).not_to_be_visible()
    button("更多操作").click()
    expect(button("重新翻译本章")).to_be_visible()
    button("关闭更多操作").click()
    print("PASS settings, prompt flush, CLI translation, SSE resume and reader refresh")

    go(route + "/reader/1", ".parallel")
    model.result = {"revisions": [{"row": 1, "text": "It swung open.", "reason": "主语更简洁"}]}
    button("选择段落").click()
    page.get_by_label("选择第 1 行", exact=True).check()
    unchanged = page.locator(".parallel").last.element_handle()
    button("精修选中 1 段").click()
    expect(page.get_by_label("本次精修意见")).to_have_value("")
    button("开始精修").click()
    expect(page.locator(".en p").first).to_have_text("It swung open.", timeout=16000)
    assert unchanged.evaluate("(node) => node.isConnected")
    assert chapter.read_bytes() == b"It swung open.\r\n\r\nThe wind scattered leaves.\r\nThe door opened.\r\n"
    expect(button("精修批注")).to_be_visible()
    model.result = {"translations": [{"row": 3, "text": "It opened again."}]}
    button("选择段落").click()
    page.get_by_label("选择第 3 行", exact=True).check()
    button("局部重译").click()
    expect(page.get_by_label("本次重译意见")).to_have_value("")
    expect(page.get_by_role("dialog")).to_contain_text("备份")
    button("开始重译").click()
    expect(page.locator(".en p").last).to_have_text("It opened again.", timeout=16000)
    assert chapter.read_bytes() == b"It swung open.\r\n\r\nThe wind scattered leaves.\r\nIt opened again.\r\n"
    print("PASS refine and retranslate keep unrelated duplicate lines, line endings and unchanged DOM")

    saved_chapter = chapter.read_bytes()
    model.result = {"translated_content": "Cancelled result."}
    model.started.clear()
    model.release.clear()
    button("更多操作").click()
    button("重新翻译本章").click()
    expect(page.get_by_role("dialog")).to_contain_text("备份")
    button("开始翻译").click()
    expect_job("进行中", keep_open=True)
    assert model.started.wait(12)
    button("停止").click()
    expect(entries.first.get_by_role("status")).to_have_text("已取消", timeout=20000)
    # The cancellation happened with the panel open. It and both edits are unread.
    expect(unread).to_have_count(3)
    mark_one.click()
    expect(unread).to_have_count(2)
    button("关闭任务通知").click()
    model.release.set()
    expect(bell).to_have_attribute("title", "任务通知 · 已完成（未读）")
    page.reload()
    expect(bell).to_have_attribute("title", "任务通知 · 已完成（未读）")
    bell.click()
    expect(entries).to_have_count(4)
    expect(unread).to_have_count(2)
    expect(mark_one).not_to_be_visible()
    mark_all.click()
    expect(unread).to_have_count(0)
    expect(mark_all).to_be_disabled()
    button("关闭任务通知").click()
    expect(bell).to_have_attribute("title", "任务通知")
    page.reload()
    bell.click()
    expect(entries).to_have_count(4)
    expect(unread).to_have_count(0)
    expect(mark_all).to_be_disabled()
    button("关闭任务通知").click()
    print("PASS explicit single and bulk notification reads survive reload without clearing history")
    assert chapter.read_bytes() == saved_chapter
    assert not (root / "works/.pending").exists()
    print("PASS cancellation waits for the CLI to exit and keeps the original chapter")

    model.result = {"translated_content": "Late result."}
    model.started.clear()
    model.release.clear()
    button("更多操作").click()
    button("重新翻译本章").click()
    button("开始翻译").click()
    expect_job("进行中")
    assert model.started.wait(12)
    data = page.request.get(base + api + "/text/1").json()
    assert page.request.post(base + api + "/text/1", data={
        "text": "Concurrent edit.", "side": "translated", "version": data["version"]}).ok
    model.release.set()
    expect_job("任务失败", keep_open=True)
    expect(notifications.locator("pre")).to_contain_text(".pending")
    assert chapter.read_text() == "Concurrent edit."
    assert next((root / "works/.pending").glob("*.txt")).read_text() == "Late result."
    expect(entries).to_have_count(5)
    expect(unread).to_have_count(1)
    expect(entries.nth(1).get_by_role("status")).to_have_text("已取消")
    with page.expect_response(re.compile(r"/api/jobs/[0-9a-f]+$")) as historical:
        entries.last.get_by_role("button").click()
    assert historical.value.ok
    expect(entries.last.locator("pre")).to_be_visible()
    expect(entries.first.locator("pre")).not_to_be_visible()
    entries.last.get_by_role("link", name="查看任务章节").click()
    expect(notifications).not_to_be_visible()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "2")
    print("PASS concurrent model/editor writes, notification history and on-demand task details")

    go(route + "/edit/1", ".editor")
    text = page.locator("textarea.editor")
    expect(text).to_have_value("Concurrent edit.")
    text.fill("Draft.")
    page.reload()
    button("恢复草稿").click()
    expect(text).to_have_value("Draft.")
    chapter.write_text("Second window.", encoding="utf-8")
    button("保存译文").click()
    expect(button("下载草稿")).to_be_visible()
    assert chapter.read_text() == "Second window."
    button("重新载入").click()
    button("恢复草稿").click()
    text.press("Control+s")
    expect(button("保存译文")).to_be_disabled()
    expect(page.locator("main")).to_contain_text("未修改")
    assert chapter.read_text() == "Draft."
    def delayed_save(intercept):
        response = intercept.fetch()
        text.fill("New input during save.")
        intercept.fulfill(response=response)

    page.route("**/text/1", delayed_save, times=1)
    text.fill("First snapshot.")
    button("保存译文").click()
    expect(text).to_have_value("New input during save.")
    expect(button("保存译文")).to_be_enabled()
    expect(page.locator("main")).to_contain_text("有未保存的更改")
    assert chapter.read_text() == "First snapshot."
    button("保存译文").click()
    expect(page.locator("main")).to_contain_text("未修改")
    assert chapter.read_text() == "New input during save."
    button("新建章节").click()
    expect(page.get_by_label("新章号")).to_have_value("3")
    page.locator("textarea.editor").fill("第三章。")
    button("保存原文").click()
    expect(page.locator("main select")).to_have_value("3")
    assert (work / "3_origin.txt").read_text() == "第三章。"
    go(route + "/reader/3", ".parallel")
    go(route + "/edit/3", ".editor")
    expect(page.get_by_text("保存后创建", exact=True)).to_be_visible()
    text.fill("　 \t")
    button("保存译文").click()
    expect(page.get_by_text("暂无译文", exact=True)).to_be_visible()
    expect(page.locator('main select option[value="3"]')).to_contain_text("缺译文")
    go(route + "/reader/3", ".parallel")
    expect(page.locator(".chapter-nav")).to_contain_text("待翻译")
    expect(button("翻译本章")).to_be_visible()
    expect(button("精修整章")).not_to_be_visible()
    go(route + "/edit/3", ".editor")
    expect(text).to_have_value("　 \t")
    text.fill("Chapter Three.")
    button("保存译文").click()
    expect(page.get_by_text("暂无译文", exact=True)).not_to_be_visible()
    go(route + "/reader/3", ".parallel")
    expect(page.locator(".chapter-nav")).to_contain_text("已翻译")
    print("PASS blank translation remains editable and counts as pending until filled")
    button("更多操作").click()
    button("删除本章").click()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "2")
    assert not (work / "3_origin.txt").exists()
    print("PASS editor draft recovery, 409, save, create and delete")

    go("/#/import", ".drop-area")
    page.locator("input[type=file]").set_input_files(root / "倒序.epub")
    expect(page.locator(".scan-row").first).to_contain_text("第1章")
    button("确认导入").click()
    expect(page.locator(".passage.zh").first).to_contain_text("第1章")
    assert (root / "works/倒序/1_origin.txt").read_text().startswith("第1章")
    assert (root / "works/倒序/2_origin.txt").read_text().startswith("第2章")
    button("更多操作").click()
    button("删除本章").click()
    expect(page.locator(".chapter-picker")).to_have_attribute("data-chapter", "2")
    button("更多操作").click()
    button("删除本章").click()
    expect(page.get_by_label("新章号")).to_have_value("1")
    page.locator("textarea.editor").fill("恢复章节")
    button("保存原文").click()
    expect(page.locator("main select")).to_have_value("1")
    assert (root / "works/倒序/1_origin.txt").read_text() == "恢复章节"
    for width in (320, 390, 768, 1360):
        page.set_viewport_size({"width": width, "height": 844})
        for path, selector in [("/#/overview", ".shelf"), (route + "/reader/1", ".parallel"),
                               (route + "/glossary", "button.term-row"), (route + "/edit/1", ".editor"),
                               ("/#/settings", "form"), ("/#/import", ".drop-area"),
                               ("/#/global-glossary", ".term-list")]:
            go(path, selector)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, path)
        bell.click()
        expect(entries).to_have_count(5)
        expect(mark_all).to_be_enabled()
        expect(mark_one).to_be_visible()
        assert notifications.evaluate("""el => el.getBoundingClientRect().left >= 0 &&
            el.getBoundingClientRect().right <= innerWidth && el.scrollWidth <= el.clientWidth""")
        page.mouse.click(4, 4)
        expect(notifications).not_to_be_visible()
        if width == 390:
            button("打开导航").click()
            expect(page.locator("#sidebar")).to_be_visible()
            expect(button("关闭导航")).to_be_focused()
            expect(page.locator(".stage")).to_have_attribute("inert", "")
            page.keyboard.press("Escape")
            expect(page.locator("#sidebar")).not_to_be_visible()
            expect(button("打开导航")).to_be_focused()
    print("PASS EPUB import, seven views and four viewport sizes")

    # The task outlives its original work name. Never link to a missing book.
    assert page.request.post(base + api + "/rename", data={"name": "雾港新编"}).ok
    page.reload()
    go("/#/overview", ".work")
    expect(page.locator(".book-title").filter(has_text="雾港新编")).to_be_visible()
    bell.click()
    expect(entries).to_have_count(5)
    expect(entries.first.locator("pre")).to_contain_text(".pending")
    expect(entries.first.get_by_role("link")).to_have_count(0)
    assert not errors, errors
    print("PASS task details survive a renamed book without a stale reader link")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM") or shutil.which("chromium"))
        try:
            run(browser.new_page(permissions=["clipboard-read", "clipboard-write"]), *installation)
        finally:
            browser.close()
