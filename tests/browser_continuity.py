"""Browser checks for long-range continuity, review, and opt-in model calls on loopback."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote

from browser_webpanel import BOOK, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novelkit import storage

SHOTS = os.getenv("WORKFLOW_SHOTS")


def wait_for_job(page, base, job):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = page.request.get(f"{base}/api/jobs/{job['id']}").json()["job"]
        if state["state"] != "running":
            return state
        page.wait_for_timeout(80)
    raise AssertionError("job timed out")


def queue_candidate(work, chapter, draft, reason):
    with storage.locked():
        try:
            storage.keep_pending(
                work, chapter, draft, reason, expected=storage.version(work, chapter)
            )
        except storage.Conflict:
            pass


def verify_writeback(page, base, api, work, model):
    for n in [401, 402]:
        (work / f"{n}_origin.txt").write_text("天要亮了。", encoding="utf-8")
    model.result = {"translated_content": ["It was almost dawn."]}
    calls = len(model.calls)
    model.started.clear()
    model.release.clear()
    try:
        job = page.request.post(api + "/translate", data={"chapter": "401-402"}).json()[
            "job"
        ]
        assert model.started.wait(12)
        version = page.request.get(api + "/text/402").json()["version"]
        saved = page.request.post(
            api + "/text/402",
            data={
                "version": version,
                "side": "translated",
                "create": True,
                "text": "Dawn broke over the bay.",
            },
        )
        assert saved.json()["changed"]
    finally:
        model.release.set()
    assert wait_for_job(page, base, job)["state"] == "failed"
    assert len(model.calls) == calls + 1
    assert (work / "401_translated.txt").read_text() == "It was almost dawn."
    assert (work / "402_translated.txt").read_text() == "Dawn broke over the bay."
    assert not list((work.parent.parent / "log").rglob("*.versions.json"))
    print(
        "PASS queued chapter edited while translating an earlier chapter, no extra call"
    )
    previous = "The Ark had drifted on the sea for 42 days. The crew survived on dew."
    (work / "glossary.json").write_text(json.dumps({"fixed_terms": {"方舟": "Ark"}}))
    for n, action, field in [
        (403, "refine", "revisions"),
        (404, "retranslate", "translations"),
    ]:
        (work / f"{n}_origin.txt").write_text(
            "方舟在海上已经漂了 42 天，船员们靠露水活了下来。", encoding="utf-8"
        )
        (work / f"{n}_translated.txt").write_text(previous, encoding="utf-8")
        version = page.request.get(api + f"/text/{n}").json()["version"]
        model.result = {
            field: [{"row": 1, "text": "They lived.", "reason": "A shorter line."}]
        }
        job = page.request.post(
            api + "/" + action, data={"chapter": n, "rows": [1], "version": version}
        ).json()["job"]
        assert wait_for_job(page, base, job)["state"] == "failed"
        assert (work / f"{n}_translated.txt").read_text() == previous
        assert "Ark" in model.calls[-1]["messages"][-1]["content"]
        (entry,) = page.request.get(api + f"/chapter/{n}").json()["insights"]["pending"]
        preview = page.request.get(api + f"/review/{n}/{entry['id']}").json()
        assert preview["before"] == previous and preview["after"] == "They lived.", (
            preview
        )
    print(
        "PASS unsafe selected refinement and retranslation remain reviewable, original intact"
    )


def run(page, root, base, model):
    page.set_default_timeout(8000)
    expect.set_options(timeout=8000)
    errors, confirmations = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on("dialog", confirm)
    work = root / "works" / BOOK
    api = base + "/api/works/" + quote(BOOK, safe="")
    reader = base + "/#/work/" + quote(BOOK, safe="") + "/reader/"
    zh = "九爷是船主的女儿，水手们叫她阿九。\n“别慌，我来。”九爷接过缆绳。\n天快黑了。"
    en = (
        "Boss Nine was the shipowner's daughter. The sailors called her Nine.\n"
        + '"Steady now. My turn." Boss Nine took the rope.\nIt was getting dark.'
    )
    (work / "1_origin.txt").write_text(zh, encoding="utf-8")
    (work / "1_translated.txt").write_text(en, encoding="utf-8")
    for n in range(3, 24):
        (work / f"{n}_origin.txt").write_text("潮水退了。", encoding="utf-8")
        (work / f"{n}_translated.txt").write_text(
            "The tide went out.", encoding="utf-8"
        )
    later = "阿九脱下自己的外套，给孩子披上。\n她怕是不会来了。"
    old = "Nine covered the child with his coat.\nShe will come."
    (work / "300_origin.txt").write_text(later, encoding="utf-8")
    (work / "300_translated.txt").write_text(old, encoding="utf-8")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def shot(name):
        for width in (320, 390, 1360):
            page.set_viewport_size({"width": width, "height": 840})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            ), (name, width)
            for selector in (
                ".continuity[open] .continuity-body",
                ".reader-dock",
                ".continuity[open]",
            ):
                box = page.locator(selector)
                if box.is_visible():
                    assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1"), (
                        name,
                        width,
                        selector,
                    )
            if SHOTS and width != 320:
                page.screenshot(
                    path=str(Path(SHOTS) / f"continuity-{name}-{width}.png")
                )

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
    page.locator(".parallel").first.locator(".zh p").evaluate("""p=>{
        const r = document.createRange()
        const text = Array.from(p.childNodes).find(t=>t.textContent.startsWith("九爷"))
        r.setStart(text,0)
        r.setEnd(text,2)
        const sel=window.getSelection()
        sel.removeAllRanges()
        sel.addRange(r)
    }""")
    expect(button("建记忆卡")).to_be_visible()
    shot("lookup-tools")
    button("查上下文").click()
    expect(page.get_by_label("预览检索范围")).to_have_value("past")
    expect(page.get_by_label("待查词")).to_have_value("九爷")
    expect(page.locator("dialog.continuity[open]")).to_contain_text("没有匹配的片段")
    button("用这个词建记忆卡").click()
    expect(page.get_by_label("中文名称")).to_have_value("九爷")
    page.get_by_label("别名或其他称呼").fill("阿九")
    page.get_by_label("英文代词").select_option("she/her")
    page.get_by_label("怎么说话").fill("对孩子轻声安抚，面对挑衅时只说短句。")
    shot("card")
    button("关联本章原文").click()
    page.get_by_label("选取含名称或别名的段落").select_option(index=1)
    expect(page.get_by_label("原文连续引句")).to_have_value(zh.splitlines()[0])
    page.get_by_label("原文连续引句").fill("九爷是船主的女儿")
    shot("card-source")
    button("保存记忆卡").click()
    expect(page.locator(".continuity .info")).to_contain_text("已保存")
    button("关闭记忆与校对").click()
    page.get_by_role("checkbox", name="选择第 2 行", exact=True).check()
    shot("select")
    button("存为译例").click()
    expect(page.locator(".pick-tools")).not_to_be_visible()
    data = page.request.get(api + "/memory/300").json()
    assert data["selected"]["cards"][0]["name"] == "九爷", data
    assert "My turn" in data["selected"]["examples"][0]["en"], data
    print("PASS selection to dated character card and approved example")

    # Changing even the unquoted part of the anchored paragraph stops reuse.
    (work / "1_origin.txt").write_text(zh.replace("水手们", "船员们"), encoding="utf-8")
    assert not page.request.get(api + "/memory/300").json()["selected"]["cards"]
    page.reload()
    button("记忆与校对").click()
    button("本书记忆").click()
    button("只看失效卡片").click()
    button("编辑此版本").click()
    expect(button("保存记忆卡")).to_be_disabled()
    button("重新关联原文").click()
    expect(page.locator(".continuity .pair")).to_contain_text("船员们叫她阿九")
    button("保存记忆卡").click()
    expect(page.locator(".continuity .info")).to_contain_text("已保存")
    button("第 1 章 · 原文第 1 段").click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("船员们叫她阿九")
    assert page.request.get(api + "/memory/300").json()["selected"]["cards"]
    print("PASS card evidence, stale status, explicit rebinding and jumping to the source")

    page.goto(reader + "300")
    expect(page.locator(".parallel")).to_have_count(2)
    shot("reader")
    page.locator(".parallel").first.locator(".zh p").evaluate("""p=>{
        const walker=document.createTreeWalker(p,NodeFilter.SHOW_TEXT)
        let t
        while ((t=walker.nextNode())) { if (t.textContent.startsWith('阿九')) break }
        const r=document.createRange()
        r.setStart(t,0)
        r.setEnd(t,2)
        const s=window.getSelection()
        s.removeAllRanges()
        s.addRange(r)
    }""")
    button("查上下文").click()
    expect(page.get_by_label("待查词")).to_have_value("阿九")
    expect(page.locator("dialog.continuity[open]")).to_contain_text("船主的女儿")
    expect(page.locator("dialog.continuity[open]")).to_contain_text("指定词")
    shot("lookup")
    page.get_by_label("待查词").fill("不存在的名字")
    button("查词").click()
    expect(page.locator("dialog.continuity[open]")).to_contain_text(
        "实际出现的中文原词"
    )
    button("恢复自动").click()
    expect(page.get_by_label("待查词")).to_have_value("")
    expect(page.locator("dialog.continuity[open]")).to_contain_text("前文 · 第 1 章")
    button("关闭记忆与校对").click()
    assert not model.calls
    print(
        "PASS selected word lookup, explicit manual search, aliases and preview recovery"
    )
    button("记忆与校对").click()
    panel = page.locator("dialog.continuity[open]")
    expect(panel).to_contain_text("代词指向")
    expect(panel).to_contain_text("译得太肯定")
    shot("review")
    button("检索预览").click()
    page.get_by_label("预览检索范围").select_option("past")
    expect(panel).to_contain_text("Steady now.")
    expect(panel).to_contain_text("前文 · 第 1 章")
    shot("recall")
    button("本书记忆").click()
    expect(panel).to_contain_text("从本章另存")
    button("从本章另存").click()
    expect(page.get_by_label("从第几章生效")).to_have_value("300")
    page.get_by_label("身份与关系").fill("成为船长。")
    button("保存记忆卡").click()
    expect(panel).to_contain_text("成为船长")
    assert "成为船长" not in str(
        page.request.get(api + "/memory/299").json()["selected"]
    )
    shot("memory")
    assert not model.calls
    print(
        "PASS local tone checks, alias recall, approval list, dated revision and responsive layouts"
    )

    model.result = {
        "cards": [
            {
                "name": "阿九",
                "facts": "给孩子披上衣服",
                "evidence": "阿九脱下自己的外套",
            },
            {"name": "外来角色", "facts": "模型虚构", "evidence": "没有这句"},
        ]
    }
    button("从本章提取草稿").click()
    expect(button("核对并编辑")).to_be_visible(timeout=15000)
    assert len(model.calls) == 1 and "发送给当前模型" in confirmations[-1]
    assert "Steady now" not in str(model.calls[0]) and "My turn" not in str(
        model.calls[0]
    )
    assert len(json.loads((work / "memory.json").read_text())["cards"]) == 2
    button("核对并编辑").click()
    expect(panel).to_contain_text("阿九脱下自己的外套")
    expect(panel).not_to_contain_text("外来角色")
    button("取消").click()
    panel.locator(".segments button").last.click()
    button("扫描全书").click()
    expect(panel).to_contain_text("已扫描 24 章")
    page.get_by_label("筛选全书校对").fill("代词")
    shot("scan")
    panel.locator(".row-result").first.click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("阿九")
    button("返回校对").click()
    expect(panel).to_contain_text("重新扫描全书")
    expect(page.get_by_label("筛选全书校对")).to_have_value("代词")
    page.get_by_label("筛选全书校对").fill("再次")
    panel.locator(".row-result").first.click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("门又开了")
    assert "/reader/0?" in page.url
    print(
        "PASS opt-in model drafts, origin quotes, multi-page book scan and jumping between chapters"
    )

    revision = "Nine wrapped him in a coat.\nShe will come."
    queue_candidate(work, 300, revision, "请核对第 1 行")
    page.goto(reader + "300")
    page.locator(".review-banner button").click()
    button("对比候选稿").click()
    expect(page.get_by_label("候选译文")).to_have_value(revision)
    expect(button("看改动")).to_have_attribute("aria-pressed", "true")
    expect(panel.locator(".change-list del")).to_have_text(old.splitlines()[0])
    shot("compare")
    button("原译文").click()
    expect(panel).to_contain_text(old.splitlines()[0])
    button("关闭记忆与校对").click()

    # Simulate a candidate queued by the old level-30 false positive, then
    # generate a real sign error through the panel with the local fake model.
    original = "他们遇到了30级的首领。\n气温降到了零下30度。"
    correct = "They met a level-30 boss.\nThe temperature fell to -30 degrees."
    unsafe = correct.replace("-30 degrees", "30 degrees")
    target = work / "2_translated.txt"
    (work / "2_origin.txt").write_text(original, encoding="utf-8")
    queue_candidate(work, 2, correct, "第 1 段请核对 30 的正负号")
    banner = page.locator(".review-banner")
    draft = page.get_by_label("候选译文")

    def open_initial(expected, *, scan=False):
        expect(banner).to_contain_text("初译待确认")
        expect(banner).not_to_contain_text("已保留原稿")
        assert not target.exists()
        button("查看初译 · 1").click()
        expect(panel).to_contain_text("初译待确认 · 1 份")
        if scan:
            button("扫描全书").click()
            expect(panel).to_contain_text("已扫描 25 章")
            search = page.get_by_label("筛选全书校对")
            search.fill("初译")
            expect(button("核对 1 份初译")).to_be_visible()
            expect(button("核对 1 份候选稿")).to_have_count(0)
            search.fill("候选稿")
            expect(button("核对 1 份初译")).to_be_visible()
            expect(button("核对 1 份候选稿")).to_be_visible()
        button("核对初译").click()
        expect(draft).to_have_value(expected)
        expect(panel).to_contain_text("初译待确认")
        expect(panel.locator(".change-list")).to_have_text(original)
        for label in ("看改动", "原译文", "保留原稿"):
            expect(button(label)).to_have_count(0)
        for warning in ("段数已变化", "此章暂无译文"):
            expect(panel).not_to_contain_text(warning)

    calls = len(model.calls)
    page.goto(reader + "2")
    open_initial(correct)
    button("忽略初译").click()
    expect(panel).not_to_be_visible()
    expect(banner).not_to_be_visible()
    assert not target.exists()

    model.result = {"translated_content": unsafe.splitlines()}
    job = page.request.post(api + "/translate", data={"chapter": 2}).json()["job"]
    assert wait_for_job(page, base, job)["state"] == "failed"
    page.reload()
    expect(banner).to_contain_text("第 2 段请核对 30 的正负号")
    open_initial(unsafe, scan=True)
    shot("initial-review")
    draft.fill(correct)
    button("采用初译").click()
    expect(panel).not_to_be_visible()
    expect(banner).not_to_be_visible()
    assert target.read_text() == correct
    assert len(model.calls) == calls + 1
    assert {
        p.read_text() for p in (work.parent / ".pending").glob(f"{BOOK}-2-*.txt")
    } == {correct, unsafe}

    # Checking a first draft must not overwrite the user's revision comparison preference.
    page.goto(reader + "300")
    banner.locator("button").click()
    button("对比候选稿").click()
    expect(button("原译文")).to_have_attribute("aria-pressed", "true")
    expect(panel).to_contain_text(old.splitlines()[0])
    print(
        "PASS dismiss and adopt first drafts against Chinese, preserving revision preferences"
    )
    button("中文原文").click()
    expect(panel).to_contain_text("阿九脱下自己的外套")
    revised = "Nine draped her coat over the child.\nShe probably won’t come."
    page.get_by_label("候选译文").fill(revised)
    button("采用核对稿").click()
    expect(panel).not_to_be_visible()
    expect(page.locator(".review-banner")).not_to_be_visible()
    assert (work / "300_translated.txt").read_text() == revised
    assert any(
        p.read_text() == old for p in (work / ".backups").rglob("*") if p.is_file()
    )
    assert not errors, errors
    print(
        "PASS compare, edit and adopt the candidate, preserve the original and review files"
    )
    button("翻译选项").click()
    toggle = page.get_by_label("使用本书记忆卡与已校译例")
    expect(toggle).to_be_checked()
    toggle.uncheck()
    button("关闭翻译选项").click()
    button("记忆与校对").click()
    button("检索预览").click()
    expect(panel).to_contain_text("0 张卡片 · 0 条已校译例")
    expect(panel).not_to_contain_text("My turn.")
    button("关闭记忆与校对").click()
    button("翻译选项").click()
    toggle.check()
    button("关闭翻译选项").click()
    print("PASS disabling memory for a single book without deleting user data")
    if page.request.get(api + "/chapter/300").json()["insights"]["semantic"]["ready"]:
        calls = len(model.calls)
        button("翻译选项").click()
        shot("options")
        with page.expect_response(api + "/index-book") as response:
            button("建立并启用本地向量索引").click()
        job = response.value.json()["job"]
        state = wait_for_job(page, base, job)
        assert state["state"] == "done", state
        button("翻译选项").click()
        expect(page.get_by_label("用本地向量补查近义段落")).to_be_checked()
        button("关闭翻译选项").click()
        button("记忆与校对").click()
        button("检索预览").click()
        expect(page.get_by_label("预览本地向量检索")).to_be_checked()
        expect(panel).to_contain_text("Steady now.")
        assert len(model.calls) == calls
        assert (work / ".semantic" / "1.bin").exists()
        print(
            "PASS indexing on CPU, enabling semantic retrieval and previewing without a chat request"
        )
    verify_writeback(page, base, api, work, model)
    assert not errors, errors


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
                page.screenshot(path=str(Path(SHOTS) / "continuity-failed.png"))
            raise
        finally:
            browser.close()
