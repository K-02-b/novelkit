"""Use the actual review session to check record boundaries and source IDs."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import story, story_tools


class ReviewPanels(unittest.TestCase):
    def session(self, lines, paragraph):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        work = Path(root.name)
        (work / "36_origin.txt").write_text("\n".join(lines), encoding="utf-8")
        quote = lines[paragraph - 1]
        item = {
            "id": "D",
            "kind": "identity",
            "chapter": 36,
            "paragraph": paragraph,
            "quote": quote,
            "digest": story._digest(quote),
        }
        return story_tools.Session(story_tools.Index(work, 36), evidence={"D": item})

    def test_shen_xin_context_and_followup_stop_before_the_next_player(self):
        lines = ["众人往前走。"] * 52 + [
            "【玩家id——沈心】",
            "【等级：39】",
            "【职业：圣剑士】",
            "…",
            "【玩家id——桦木皮】",
            "【等级：39】",
            "【职业：法师】",
        ]
        session = self.session(lines, 53)
        (window,) = json.loads(session.lookup("get_context", {"id": "D"}))
        self.assertEqual(window, session.context("D"))
        self.assertEqual(window["panel"], {"start": 53, "end": 55})
        self.assertEqual(
            window["passages"],
            [
                {"chapter": 36, "paragraph": i, "text": lines[i - 1]}
                for i in range(53, 56)
            ],
        )
        self.assertEqual(set(session.passages), {(36, i) for i in range(53, 56)})
        self.assertNotIn("法师", str(window))
        self.assertNotIn("转职", str(window))

    def test_neighboring_players_without_separator_and_open_attributes(self):
        player = [
            "【玩家 ID】沈心",
            "【等级：39】",
            "【职业】圣剑士",
            "【所属区服：贪婪服】",
            "【排位：999】",
            "【天赋：风暴】",
            "【意识轮换频率：每日一次】",
            "【技能：回响】",
        ]
        second = ["【玩家id——桦木皮】", "【职业：法师】", "【技能：遁形】"]
        for paragraph in (1, 3, 8, 9, 11):
            with self.subTest(paragraph=paragraph):
                window = self.session(player + second, paragraph).context("D")
                self.assertEqual(
                    [r["text"] for r in window["passages"]],
                    player if paragraph <= 8 else second,
                )
        # A missing field may never be filled from the next character.
        window = self.session(player[:1] + second, 1).context("D")
        self.assertEqual([r["text"] for r in window["passages"]], player[:1])

    def test_plain_dossiers_and_skill_cards(self):
        for card in (
            ["角色档案", "姓名：阿景", "年龄：六岁", "特长：翻跟头"],
            ["【技能说明】", "[名称]飞天", "[效果：凌空]", "冷却时间: 36秒"],
            ["〔装备名称：落日〕", "〔品阶：二阶〕", "〔说明：以光为刃〕"],
        ):
            with self.subTest(card=card):
                window = self.session(["前文。", *card, *card, "后文。"], 3).context(
                    "D"
                )
                self.assertEqual(window["panel"], {"start": 2, "end": len(card) + 1})
                self.assertEqual([row["text"] for row in window["passages"]], card)

    def test_narrative_and_deliberate_paging_are_not_locked_to_a_panel(self):
        lines = [
            "甲：今天去哪？",
            "乙：去看日落。",
            "【玩家id：沈心】",
            "【职业：圣剑士】",
            "他笑道：真好。",
        ]
        self.assertNotIn("panel", self.session(lines, 1).context("D"))
        session = self.session(lines, 3)
        self.assertEqual(session.context("D")["panel"], {"start": 3, "end": 4})
        self.assertEqual(session.context("D", offset=-1, radius=0)["text"], lines[1])

    def test_oversized_panel_remains_bounded(self):
        lines = ["【玩家id：沈心】"] + [f"【属性{i}：{'强' * 300}】" for i in range(50)]
        session = self.session(lines, 1)
        (window,) = json.loads(session.lookup("get_context", {"id": "D"}))
        self.assertTrue(window["truncated"])
        self.assertLessEqual(len(story_tools._json([window])), 3600)
        self.assertNotIn((36, 50), session.passages)
        self.assertEqual(session.context("D", offset=49, radius=0)["paragraph"], 50)
