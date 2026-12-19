"""Keep a story queue's place when approving drafts and checking their source."""

import os
import shutil
import sys
from urllib.parse import quote

from browser_webpanel import BOOK, ROOT, TOKEN, fixture
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from novelkit import story


def seed(work):
    drafts = []
    for n in range(1, 27):
        # One record matches only the search and another only the category.
        subject = f"守卫{n:02}"
        line = subject + ("驻守南港。" if n == 26 else "驻守北港。")
        drafts.append(
            {
                "chapter": 2,
                "paragraph": n,
                "kind": "event" if n == 25 else "identity",
                "subject": subject,
                "quote": line,
                "value": line,
            }
        )
    (work / "2_origin.txt").write_text(
        "\n".join(d["quote"] for d in drafts), encoding="utf-8"
    )
    assert story.add_drafts(work, drafts) == len(drafts)


def run(page, root, base, model):
    work = root / "works" / BOOK
    seed(work)
    route = base + "/#/work/" + quote(BOOK, safe="")
    errors = []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())
    queue = page.locator(".story-memory")
    search = queue.get_by_label("搜索剧情记忆")
    kind = queue.get_by_label("剧情记忆类别")
    position = queue.get_by_text("11–20 / 23", exact=True)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def checkbox(n):
        return page.get_by_label(f"选择草稿 守卫{n:02}", exact=True)

    def entry(n):
        return queue.locator("article.entry").filter(has=checkbox(n))

    source = entry(18).get_by_role("button", name="第 2 章 · 原文第 18 段")

    def second_page():
        queue.locator("summary").filter(has_text="搜索与筛选").or_(
            queue.locator("summary").filter(has_text="全部类别")
        ).click()
        search.fill("北港")
        kind.select_option("identity")
        queue.get_by_label("剧情记忆每页条数").select_option("10")
        button("下一页").click()

    def inspect():
        source.evaluate("el => el.scrollIntoView({block: 'center'})")
        source.click()
        expect(page.locator(".parallel.reviewing")).to_contain_text("守卫18驻守北港。")
        expect(page.get_by_text("返回剧情记忆", exact=True)).to_be_visible()

    def restored():
        expect(position).to_be_visible()
        expect(search).to_have_value("北港")
        expect(kind).to_have_value("identity")
        expect(checkbox(18)).to_be_checked()
        expect(checkbox(19)).not_to_be_checked()
        expect(source).to_be_in_viewport()

    page.goto(base)
    page.locator("input[name=token]").fill(TOKEN)
    button("进入面板").click()
    expect(page.locator(".work")).to_have_count(2)
    page.goto(route + "/analysis")
    button("审核中心").click()
    button("全选全部待审").click()
    expect(queue.get_by_text("已选 26 条", exact=True)).to_be_visible()
    second_page()
    expect(queue.get_by_text("11–20 / 24", exact=True)).to_be_visible()
    expect(checkbox(18)).not_to_be_checked()
    button("全选匹配待审").click()
    expect(queue.get_by_text("已选 24 条", exact=True)).to_be_visible()
    queue.get_by_label("全选当前页").uncheck()
    expect(queue.get_by_text("已选 14 条", exact=True)).to_be_visible()
    size = queue.get_by_label("剧情记忆每页条数")
    size.select_option("20")
    expect(checkbox(1)).to_be_checked()
    expect(checkbox(18)).not_to_be_checked()
    button("刷新剧情记忆").click()
    expect(queue.get_by_text("已选 14 条", exact=True)).to_be_visible()
    button("清空选择").click()
    expect(checkbox(1)).not_to_be_checked()
    size.select_option("10")
    button("下一页").click()
    print(
        "PASS page, filtered and whole-book selections survive pagination and refresh"
    )
    approve = entry(17).get_by_role("button", name="确认使用")
    approve.evaluate("el => el.scrollIntoView({block: 'center'})")
    approve.click()
    expect(position).to_be_visible()
    expect(entry(17)).to_have_count(0)
    expect(entry(18)).to_be_in_viewport()
    print("PASS approving a draft on page two keeps the next record in view")

    button("上一页").click()
    checkbox(1).check()
    button("下一页").click()
    checkbox(18).check()
    checkbox(19).check()
    changed = checkbox(19).input_value()
    inspect()
    # A second reviewer changes one checked draft and restores it before return.
    # Its ID still exists, but its revision no longer matches the user's choice.
    state = story.book(work)
    for action in ("reject", "restore"):
        state = story.update(
            work, {"version": state["version"], "action": action, "ids": [changed]}
        )
    page.get_by_text("返回剧情记忆", exact=True).click()
    restored()
    expect(queue.get_by_text("已选 2 条", exact=True)).to_be_visible()
    inspect()
    page.go_back()
    restored()
    print(
        "PASS both return paths restore book filters, page, anchor and unchanged checks"
    )

    page.goto(route + "/reader/1")
    button("记忆与校对").click()
    button("剧情记忆").click()
    section = page.get_by_label("剧情记忆功能")
    section.select_option("queue")
    second_page()
    checkbox(18).check()
    inspect()
    page.get_by_text("返回剧情记忆", exact=True).click()
    expect(page.locator("dialog.continuity[open] h2").first).to_contain_text("第 1 章")
    expect(section).to_have_value("queue")
    restored()
    print(
        "PASS cross-chapter inspection restores the original chapter and queue dialog"
    )

    section.select_option("tree")
    tree = queue.locator(".story-tree")
    tree.get_by_label("搜索记忆树").fill("守卫18")
    tree.get_by_role("button", name="守卫18").click()
    tree.get_by_role("button", name="身份").click()
    link = tree.get_by_role("button", name="第 2 章 · 原文第 18 段")
    link.click()
    expect(page.locator(".parallel.reviewing")).to_contain_text("守卫18驻守北港。")
    page.go_back()
    expect(section).to_have_value("tree")
    expect(tree.get_by_label("搜索记忆树")).to_have_value("守卫18")
    expect(link).to_be_in_viewport()
    assert not errors, errors
    assert not model.calls
    print("PASS memory tree search and open branches survive a source lookup")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 812}), *installation)
        finally:
            browser.close()
