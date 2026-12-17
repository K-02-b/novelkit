"""Run term adjudication through the mobile panel and a real translation worker."""

import json
import os
import shutil

from browser_cover import TEXT_MODEL
from browser_planning import EARLY, TRUTH, Planner, PlanningModel
from browser_planning import PROOF as CHARACTER_PROOF
from browser_webpanel import fixture
from playwright.sync_api import expect, sync_playwright

PROOF = "灵脉是指贯穿山脉的地下能量网络。"
OLD = "Spirit Meridian"
NEW = "Ley Line"
LOCK = "Aether Vein"
NOTE = "用作专有名词时两个词的首字母均大写。"


class TermModel(PlanningModel):
    def proposal(self, body):
        if self.path.startswith("/text/"):
            return super().proposal(body)
        if body["messages"][-1]["role"] == "user":
            return self.query(body, "get_context", {"id": "120:2"})
        return {
            "plans": [
                {
                    "entity": "灵脉",
                    "attribute": "固定译名",
                    "context": "",
                    "truth": "地下能量网络",
                    "established_from": 1,
                    "revealed_at": 120,
                    "reason": "后文明确了地理含义。",
                    "alternatives": [{"translation": OLD, "reason": "易误解为经络"}],
                    "rules": [
                        {
                            "start": 1,
                            "end": None,
                            "translation": NEW,
                            "instruction": "",
                        }
                    ],
                    "evidence": [{"chapter": 120, "paragraph": 2, "quote": PROOF}],
                }
            ]
        }


def translation_name(prompt):
    # Previous translations may still mention the old name. Check the actual
    # glossary sent to the worker independently of that historical context.
    system = next(m["content"] for m in json.loads(prompt) if m["role"] == "system")
    glossary, _ = json.JSONDecoder().raw_decode(system.split("【术语库】\n")[-1])
    return glossary["fixed_terms"]["灵脉"]


def run(page, root, base, model):
    model.RequestHandlerClass = TermModel
    ui = Planner(page, root, base, model)
    work = ui.work
    for n, text in [
        (1, "夏尔提到了灵脉。"),
        (2, "夏尔看到了灵脉。"),
        (3, "灵脉消失了。"),
        (120, CHARACTER_PROOF + "\n" + PROOF),
    ]:
        (work / f"{n}_origin.txt").write_text(text, encoding="utf-8")
    (work / "1_translated.txt").write_text(
        f"Charles mentioned the {OLD}.", encoding="utf-8"
    )
    original = work / "glossary_1.json"
    original.write_text(json.dumps({"fixed_terms": {"灵脉": OLD}}), encoding="utf-8")
    before = {p: p.read_bytes() for p in work.iterdir() if p.is_file()}
    ui.open()
    ui.choose("人物分析", "text", TEXT_MODEL)
    ui.field("指定人物").fill("夏尔")
    ui.post(ui.button("估算用量"))
    ui.post(ui.button("开始人物全局分析"))
    person = page.locator("article.entry").filter(has_text=TRUTH)
    ui.post(person.get_by_role("button", name="确认使用"))
    assert [call["model"] for call in model.calls] == [TEXT_MODEL, TEXT_MODEL]
    ui.button("术语审定").click()
    ui.choose("术语审定", "art", "default-art")
    ui.field("指定术语").fill("灵脉")
    ui.post(ui.button("估算用量"))
    assert len(model.calls) == 2
    ui.post(ui.button("开始术语审定"))
    first, second = model.calls[2:]
    assert first["model"] == second["model"] == "default-art"
    (target,) = json.loads(first["messages"][-1]["content"])["targets"]
    assert target["entity"] == "灵脉"
    (entry,) = target["glossary"]["entries"]
    assert entry["translation"] == OLD and not entry["locked"]
    assert PROOF in second["messages"][-1]["content"]
    print("PASS term planner uses the old glossary and checks later descriptions")

    record = page.locator("article.entry").filter(has_text=NEW)
    expect(record).to_be_visible()
    record.locator("summary").filter(has_text="备选译名").click()
    expect(record).to_contain_text(OLD)
    (active,) = ui.preview(2)["planning"]
    assert active["instruction"] == EARLY
    ui.layout("term-proposal")
    record.get_by_role("button", name="编辑").click()
    expect(ui.field("英文译名")).to_have_value(NEW)
    ui.field("翻译指令（可选）").fill(NOTE)
    ui.layout("term-editor")
    ui.post(ui.button("保存为待审核"))
    expect(record).to_contain_text(NOTE)
    ui.post(record.get_by_role("button", name="确认使用"))
    assert {row["kind"]: row["status"] for row in ui.records()} == {
        "character": "approved",
        "term": "approved",
    }
    assert all(path.read_bytes() == value for path, value in before.items())
    page.reload()
    expect(ui.field("术语审定配置组")).to_have_value(ui.groups["art"])
    expect(ui.field("术语审定模型")).to_have_value("default-art")
    ui.button("人物全局分析").click()
    expect(ui.field("人物分析配置组")).to_have_value(ui.groups["text"])
    expect(ui.field("人物分析模型")).to_have_value(TEXT_MODEL)
    print("PASS both planners retain independent choices without changing the default")

    prompt = ui.translate(2, "Charles saw the Ley Line.")
    assert EARLY in prompt and NOTE in prompt and translation_name(prompt) == NEW
    assert "地下能量网络" not in prompt and TRUTH not in prompt
    locked = work / "glossary.json"
    locked.write_text(json.dumps({"fixed_terms": {"灵脉": LOCK}}), encoding="utf-8")
    before[locked] = locked.read_bytes()
    ui.button("术语审定").click()
    ui.field("规划状态").select_option("approved")
    expect(record).to_contain_text(LOCK)
    ui.layout("term-locked")
    prompt = ui.translate(3, "The Aether Vein disappeared.")
    assert translation_name(prompt) == LOCK and NOTE not in prompt
    assert all(path.read_bytes() == value for path, value in before.items())
    ui.check()
    print("PASS effective glossary respects later manual locks and preserves old files")


if __name__ == "__main__":
    with fixture() as installation, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        try:
            run(browser.new_page(viewport={"width": 390, "height": 844}), *installation)
        finally:
            browser.close()
