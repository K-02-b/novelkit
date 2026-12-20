"""Check active defaults and per-stage overrides with a temporary panel."""

import os
import shutil

from browser_cover import TEXT_MODEL
from browser_planning import Planner
from browser_review_center import seed_queues
from browser_webpanel import fixture
from playwright.sync_api import expect, sync_playwright


def run(page, root, base, model):
    ui = Planner(page, root, base, model)
    seed_queues(ui.work)
    ui.open()
    mode = ui.field("审核模式")
    original = ("global", "default-global")
    pinned = ("global", "translator")
    standby = ("text", TEXT_MODEL)
    switched = ("text", "default-text")

    def selected(label, target, *, follows=True):
        group, name = target
        picker = ui.field(label + "配置组")
        expect(picker.locator('option[value=""]')).to_contain_text("默认")
        expect(picker).to_have_value("" if follows else ui.groups[group])
        expect(ui.field(label + "模型")).to_have_value(name)
        if follows:
            expect(
                page.get_by_text(f"跟随默认 · {group} · {name}", exact=True).first
            ).to_be_visible()

    def follow(label):
        ui.field(label + "模型").click()
        page.get_by_role("listbox", name=label + "模型选项").get_by_role(
            "option", name="默认", exact=True
        ).click()

    def estimate(endpoint, target, reviewer=None, button="估算用量"):
        with page.expect_response(
            lambda r: r.url == ui.api + "/" + endpoint and r.request.method == "POST"
        ) as event:
            ui.button(button).click()
        response = event.value
        assert response.ok, response.text()
        body = response.request.post_data_json
        assert body["action"] in {"estimate", "review-estimate"}
        assert body["profile_version"] == ui.credentials["version"]
        assert (body["profile_id"], body["model"]) == (ui.groups[target[0]], target[1])
        assert not ({"following", "default", "active"} & body.keys())
        if reviewer:
            assert body["review"] == {
                "mode": "full",
                "profile_id": ui.groups[reviewer[0]],
                "model": reviewer[1],
            }
        assert response.json()["estimate"]["model"] == target[1]

    def activate(target):
        group, name = target
        response = page.request.post(
            ui.creds,
            data={
                "action": "activate_profile",
                "version": ui.credentials["version"],
                "id": ui.groups[group],
                "model": name,
            },
        )
        assert response.ok, response.text()
        ui.credentials = response.json()["status"]
        page.reload()

    # An explicit override is independent of the other stage and the other kind.
    selected("人物分析", original)
    ui.choose("人物分析", *standby)
    mode.select_option("full")
    selected("规划审核", original)
    ui.choose("规划审核", *pinned)
    follow("规划审核")
    selected("规划审核", original)
    ui.field("指定人物").fill("雾港守卫01")
    estimate("planning", standby, original)
    ui.button("术语审定").click()
    selected("术语审定", original)
    ui.choose("术语审定", *standby)
    ui.field("术语审定配置组").select_option("")
    selected("术语审定", original)
    mode.select_option("full")
    ui.choose("规划审核", *pinned)
    ui.field("指定术语").fill("雾港灯塔01")
    estimate("planning", original, pinned)
    ui.check()
    print("PASS independent planning and linked review defaults in both selectors")

    ui.button("逐章分析").click()
    selected("分析", original)
    mode.select_option("full")
    selected("审核", original)
    ui.choose("分析", *standby)
    ui.choose("审核", *pinned)
    estimate("observer", standby, pinned)
    follow("分析")
    selected("分析", original)
    estimate("observer", original, pinned)
    activate(switched)
    selected("分析", switched)
    mode.select_option("full")
    selected("审核", pinned, follows=False)
    estimate("observer", switched, pinned)
    ui.field("审核配置组").select_option("")
    selected("审核", switched)
    estimate("observer", switched, switched)
    ui.layout("analysis-defaults")
    print(
        "PASS analysis tracks activation, pins survive and reset invalidates estimates"
    )

    # Reloading after changing the active model within the same group must
    # refresh every follower. Selecting the same model explicitly stays pinned.
    activate(standby)
    selected("分析", standby)
    ui.button("翻译规划").click()
    ui.button("人物全局分析").click()
    selected("人物分析", standby, follows=False)
    mode.select_option("full")
    selected("规划审核", standby)
    ui.button("术语审定").click()
    selected("术语审定", standby)
    mode.select_option("full")
    selected("规划审核", pinned, follows=False)
    ui.button("审核中心").click()
    for queue, reviewer in (
        ("术语规划", pinned),
        ("人物规划", standby),
        ("剧情记忆", standby),
    ):
        ui.button(queue).click()
        mode.select_option("full")
        story = queue == "剧情记忆"
        label = "审核" if story else "规划审核"
        selected(label, reviewer, follows=reviewer != pinned)
        ui.button("全选全部待审").click()
        estimate("review" if story else "planning", reviewer, button="估算审核用量")
        ui.choose(label, *switched)
        follow(label)
        selected(label, standby)
        expect(ui.button("估算审核用量")).to_be_enabled()
    ui.button("记忆管理").click()
    ui.field("记忆管理功能").select_option("organize")
    selected("整理", standby)
    ui.choose("整理", *pinned)
    field = ui.field("整理模型")
    field.fill("默认")
    field.press("Enter")
    selected("整理", standby)
    page.reload()
    selected("整理", standby)
    estimate("review", standby, button="估算整理用量")
    ui.check()
    assert not model.calls and not ui.confirmations
    print(
        "PASS three review queues and organization share resolved defaults without model calls"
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
