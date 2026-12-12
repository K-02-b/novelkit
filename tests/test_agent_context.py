"""Offline agent regression suite. Run python tests/test_agent_context.py."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_novelkit import FakeClient, FakeResponse

from novelkit import context, glossary, llm, quality, rag, storage, styles
from scripts import refine, retranslate, translate

# 12 controlled cases. Test with supplied terms and separately with local extraction.
# One labelled passage per term. Tests the real retrieval + rendering stages.
# term, local context, gold chapter, gold evidence, chapters with no useful information
CASES = [
    ("归潮", "他学会了归潮这门剑法。", 1, "归潮指的是逆着浪头出剑。", [7, 8, 9, 10]),
    ("灯塔令", "她交回了灯塔令。", 11, "灯塔令是指海运公会的通行证。", [7, 8, 9]),
    ("雀鸣", "他的耳机里再次传来雀鸣。", 4, "耳机里那段呼叫声叫做雀鸣。", [7, 8]),
    ("止步", "阿兰喊出咒语止步。", 7, "所谓止步，是骑士的禁咒。", [8, 9, 10]),
    ("雪盏", "他解下雪盏。", 2, "雪盏也就是这间酒坊的白瓷酒壶。", [5, 4, 3]),
    ("归巢", "他们在归巢接了任务。", 10, "名为归巢的旅店专门招待猎手。", [9]),
    ("鱼书", "她寄出一封鱼书。", 5, "鱼书是指南境用来传情的家信。", [4, 3]),
    ("叶子", "叶子正忙着给船员接骨。", 1, "船医叶子擅长给船员接骨。", [8, 9, 10, 11]),
    (
        "白露",
        "白露向弓手打着手势。",
        11,
        "白露是弓手的领队，举起左手发出手势。",
        [7, 8, 9, 10],
    ),
    ("天阶", "他取出天阶。", 9, "天阶是一张卷起来的旧地图。", [7, 8]),
    (
        "旧岸",
        "商人又一次来到旧岸。",
        5,
        "旧岸是西北郊一家尘封多年的客栈。",
        [7, 8, 9, 10],
    ),
    ("两仪", "她举起名为两仪的法器。", 8, "两仪是她最擅长的法器。", [7, 9, 10]),
]


def reply(**data):
    return FakeResponse(json.dumps(data, ensure_ascii=False))


class AgentCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "书"
        self.work.mkdir()
        self.source = self.work / "2_origin.txt"
        self.translated = self.work / "2_translated.txt"
        self.source.write_text("星舟停在天桥下。\n船上还有42封信。", encoding="utf-8")
        self.fixed = self.work / "glossary.json"
        self.fixed.write_text(json.dumps({"fixed_terms": {"星舟": "Starboat"}}))

    def translator(self, replies, *opts):
        args = translate.build_parser().parse_args(
            ["--dir", str(self.work), "--chapter", "2", "--retries", "0", *opts]
        )
        engine = translate.Translator(args)
        engine.client = FakeClient(replies)
        return engine

    def enable(self):
        book = styles.add(self.root, "Sample", ["奇幻"], [(1, "A", "A red parrot watched.")])
        styles.edit(self.root, book["id"], {**book, "guide": "STYLEMARK"})
        return styles.configure(self.work, {"enabled": True, "tags": ["奇幻"]})


class Agent(AgentCase):
    def test_contextual_word_cannot_become_a_fixed_name_in_the_next_chapter(self):
        senses = {"人名": "Xiaozhou", "船只": "boat"}
        self.fixed.write_text(json.dumps({"contextual_terms": {"小舟": senses}}))
        self.source.write_text("小舟在岸边的小舟上看见旧灯。", encoding="utf-8")
        translated = "Xiaozhou saw the old lamp in the boat by the shore."
        output = reply(
            translated_content=translated, new_fixed_terms={"小舟": "Xiaozhou", "旧灯": "old lamp"}
        )
        engine = self.translator(
            [output, reply(decision="keep")], "--refine", "--allow-term-changes"
        )
        result = engine.translate_chapter(2)
        self.assertEqual((result.status, result.blocked_terms), ("ok", 1))
        seen = json.loads(engine.client.chat.completions.calls[-1]["messages"][1]["content"])
        self.assertEqual(seen["glossary"]["contextual_terms"]["小舟"], senses)
        self.assertEqual(seen["proposed_terms"]["fixed_terms"], {"旧灯": "old lamp"})
        self.assertEqual(self.translated.read_text(), translated)
        for mod, key in ((retranslate, "translations"), (refine, "revisions")):
            update = {
                key: [{"row": 1, "text": translated, "reason": "保留"}],
                "new_fixed_terms": {"小舟": "Xiaozhou"},
            }
            client = FakeClient([reply(**update)])
            with patch.object(llm, "create_client", return_value=client):
                rc = mod.main(["--dir", str(self.work), "--chapter", "2", "--rows", "1"])
            self.assertEqual(rc, 0)
        store = glossary.GlossaryStore(str(self.work))
        self.assertEqual(store.chapter(2)["fixed_terms"], {"旧灯": "old lamp"})
        self.assertEqual(store.build_tracker()["fixed_terms"]["旧灯"]["value"], "old lamp")
        effective = store.filter_for_content(store.merged_up_to(3), "一叶小舟顺水漂去。")
        self.assertEqual(effective["contextual_terms"]["小舟"], senses)
        self.assertNotIn("小舟", effective["fixed_terms"])
        conflict = store.read_conflicts()[0]
        self.assertEqual((conflict["reason"], conflict["action"]), ("contextual", "ignored"))
        self.assertEqual(conflict["origin"], "work")
        found = rag.TermResearcher(str(self.work), scope="past").research(
            "一叶小舟顺水漂去。", effective, current_chapter=3
        )
        self.assertIn("小舟", [item.term for item in found])

    def test_legacy_automatic_shadows_are_ignored_but_manual_entries_survive(self):
        self.fixed.write_text(json.dumps({"contextual_terms": {"岸": {"地名": "The Shore"}}}))
        file = self.work / "glossary_1.json"
        data = {
            "fixed_terms": {"岸": "Bank", "潮": "Tide"},
            "contextual_terms": {"潮": {"潮汐": "tide", "风潮": "trend"}},
        }
        file.write_text(json.dumps(data))
        original = file.read_bytes()
        store = glossary.GlossaryStore(str(self.work))
        self.assertEqual(store.merged_up_to(2)["fixed_terms"], {})
        self.assertEqual(store.build_tracker()["fixed_terms"], {})
        self.assertEqual(file.read_bytes(), original)
        self.assertEqual(store.chapter(1)["fixed_terms"], data["fixed_terms"])
        data["_manual"] = [["fixed_terms", "岸", None]]
        file.write_text(json.dumps(data))
        store.reset()
        self.assertEqual(store.merged_up_to(2)["fixed_terms"], {"岸": "Bank"})
        self.assertEqual(store.build_tracker()["fixed_terms"]["岸"]["value"], "Bank")

    def test_simultaneous_new_contexts_take_precedence_over_auto_fixed_term(self):
        store = glossary.GlossaryStore(str(self.work))
        store.merged_for_translation(2)
        proposed = {
            "fixed_terms": {"青鸟": "bluebird"},
            "contextual_terms": {"青鸟": {"信使": "messenger", "鸟": "bluebird"}},
        }
        clean, conflicts = store.sanitize_chapter(2, proposed, allow_changes=True)
        self.assertEqual(clean["fixed_terms"], {})
        self.assertEqual(clean["contextual_terms"], proposed["contextual_terms"])
        self.assertEqual(conflicts[0]["reason"], "contextual")

    def test_keep_verdict_does_not_retranslate_and_counts_calls(self):
        self.enable()
        (self.work / "3_origin.txt").write_text("所谓天桥，是月港里的长廊。", encoding="utf-8")
        first = "Starboat stopped beneath Skybridge.\nIt was carrying 42 letters."
        client = self.translator(
            [
                reply(terms=["天桥"]),
                reply(
                    translated_content=first,
                    new_fixed_terms={"天桥": "Skybridge", "月港": "Moon Harbor"},
                ),
                reply(decision="keep"),
                reply(translated_content="Bad retry."),
            ],
            "--rag",
            "--future",
            "50",
            "--refine",
            "--instruction",
            "Stay close to the text.",
        )
        result = client.translate_chapter(2)
        calls = client.client.chat.completions.calls
        self.assertEqual(len(calls), 3)
        self.assertEqual((result.prompt_tokens, result.completion_tokens), (300, 150))
        review = json.loads(calls[2]["messages"][1]["content"])
        self.assertEqual(review["glossary"]["fixed_terms"]["星舟"], "Starboat")
        self.assertIn("STYLEMARK", review["style"])
        self.assertIn("月港", review["future"])
        self.assertEqual(review["proposed_terms"]["fixed_terms"], {"天桥": "Skybridge"})
        self.assertNotIn("天桥", review["glossary"]["fixed_terms"])
        self.assertIn("Stay close", review["supplement"])
        self.assertIn("月港", calls[1]["messages"][1]["content"])
        self.assertNotIn("月港", (self.work / "glossary_2.json").read_text())
        self.assertEqual(self.translated.read_text(), first)

    def test_ambiguous_review_cannot_trigger_an_automatic_rewrite(self):
        first = "Starboat stopped beneath Skybridge.\nIt carried 42 letters."
        for verdict in (
            FakeResponse("The translation is fine. I would leave it alone."),
            reply(feedback="No comments."),
            reply(decision="revise", rows=[2], feedback="   "),
        ):
            engine = self.translator(
                [
                    reply(translated_content=first),
                    verdict,
                    reply(translated_content="Should never be used."),
                ],
                "--refine",
            )
            self.assertEqual(engine.translate_chapter(2).status, "ok")
            self.assertEqual(len(engine.client.chat.completions.calls), 2)
            self.assertEqual(self.translated.read_text(), first)

    def test_failed_chapter_usage_survives_in_batch_summary(self):
        (self.work / "3_origin.txt").write_text("星舟停了。", encoding="utf-8")
        engine = self.translator(
            [
                reply(translated_content=["Missing the second paragraph."]),
                reply(translated_content="Starboat stopped."),
            ]
        )
        engine.args.chapter = "2-3"
        self.assertEqual(engine.run(), translate.EXIT_PARTIAL)
        self.assertEqual([item.status for item in engine.stats.outcomes], ["failed", "ok"])
        self.assertEqual(engine.stats.total_prompt_tokens, 200)
        self.assertEqual(engine.stats.total_completion_tokens, 100)
        self.assertFalse(self.translated.exists())

    def test_whole_chapter_uses_ordered_paragraphs_and_rejects_incomplete_arrays(self):
        lines = ["阿星跑向站台。", "雨停了。", "车还没来。", "她看了看表。"]
        self.source.write_text("\n\n".join(lines), encoding="utf-8")
        draft = [
            "She ran to the platform.",
            "The rain stopped.",
            "No train yet.",
            "She checked her watch.",
        ]
        engine = self.translator([reply(translated_content=draft)])
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        self.assertEqual(self.translated.read_text(), "\n".join(draft))
        sent = engine.client.chat.completions.calls[0]["messages"][1]["content"]
        self.assertEqual(
            json.loads(sent.split("<source_to_translate>")[1].split("</source_to_translate>")[0]),
            lines,
        )
        for bad in (
            [],
            draft[1:],
            draft + ["More."],
            [""] * 4,
            ["Two.\nLines."] * 4,
            ["I cannot translate this."] * 4,
        ):
            with self.subTest(bad=bad), self.assertRaises(llm.ResponseParseError):
                self.translator([reply(translated_content=bad)]).translate_chapter(2)
        self.assertEqual(self.translated.read_text(), "\n".join(draft))

    def test_flattened_automatic_revision_keeps_paragraphs_and_direct_result_is_pending(
        self,
    ):
        self.source.write_text("她到了。\n雨停了。\n车未到。\n她看表。", encoding="utf-8")
        draft = [
            "She was there.",
            "The rain stopped.",
            "No train yet.",
            "She checked the time.",
        ]
        collapsed = reply(translated_content=" ".join(draft))
        engine = self.translator(
            [
                reply(translated_content=draft),
                reply(decision="revise", rows=[2], feedback="Polish."),
                collapsed,
            ],
            "--refine",
        )
        self.assertEqual(engine.translate_chapter(2).status, "ok")
        with self.assertRaises(storage.Conflict):
            self.translator([collapsed]).translate_chapter(2)
        self.assertEqual(self.translated.read_text(), "\n".join(draft))
        self.assertEqual(next((self.root / ".pending").glob("*.txt")).read_text(), " ".join(draft))
        self.assertTrue(quality.risk("登船42人。\n下船24人。", "24 boarded.\n42 left.", {}, {}))

    def test_old_collapsed_draft_does_not_lose_an_unselected_paragraph(self):
        self.source.write_text(
            "小舟走下石阶，岸边系着一叶小舟。\n船上只有一盏旧灯，灯下压着半张信纸。\n他把信纸和信封里的那一张拼在一起。两行深蓝色的字终于接上了。\n“今晚潮水退尽的时候，别让灯塔熄灭。”",
            encoding="utf-8",
        )
        old = "Xiaozhou found a boat. There was a light in the boat. He read the letter. Keep the lighthouse lit."
        self.translated.write_text(old)
        for module, key in ((retranslate, "translations"), (refine, "revisions")):
            client = FakeClient([reply(**{key: [{"row": 2, "text": "Only the last few lines."}]})])
            with patch.object(llm, "create_client", return_value=client):
                code = module.main(
                    [
                        "--dir",
                        str(self.work),
                        "--chapter",
                        "2",
                        "--rows",
                        "2",
                        "--retries",
                        "0",
                    ]
                )
            self.assertEqual(code, module.EXIT_PARTIAL)
            self.assertEqual(self.translated.read_text(), old)
        self.assertEqual(len(list((self.root / ".pending").glob("*.txt"))), 2)

    def test_auto_rewrite_cannot_regress_numbers_or_terminology(self):
        self.enable()
        first = "Starboat stopped beneath Skybridge.\nIt was carrying 42 letters."
        for bad in (
            first.replace("42", "24"),
            first.replace("Starboat", "Starship"),
        ):
            with self.subTest(bad=bad):
                engine = self.translator(
                    [
                        reply(translated_content=first),
                        reply(decision="revise", rows=[1, 2], feedback="Polish."),
                        reply(translated_content=bad),
                    ],
                    "--refine",
                )
                result = engine.translate_chapter(2)
                self.assertEqual(result.status, "ok")
                self.assertEqual(len(engine.client.chat.completions.calls), 3)
                self.assertIn(
                    "STYLEMARK",
                    engine.client.chat.completions.calls[-1]["messages"][1]["content"],
                )
                self.assertEqual(self.translated.read_text(), first)

    def test_review_and_back_receive_context_and_count_usage(self):
        self.enable()
        client = FakeClient([])
        send = AsyncMock(return_value=FakeResponse("Reviewed."))
        client.chat.completions.create = send
        client.close = AsyncMock()
        engine = self.translator(
            [
                reply(
                    translated_content="Starboat carried 42 letters.",
                    new_fixed_terms={"天桥": "Skybridge"},
                )
            ],
            "--review",
            "--back",
            "--instruction",
            "Short sentences",
        )
        with patch("scripts.check.get_client", return_value=client):
            outcome = engine.translate_chapter(2)
        self.assertEqual(outcome.status, "ok")
        self.assertEqual((outcome.prompt_tokens, outcome.completion_tokens), (300, 150))
        self.assertEqual(send.await_count, 2)
        bodies = [call.kwargs["messages"][1]["content"] for call in send.await_args_list]
        review = next(body for body in bodies if "STYLEMARK" in body)
        self.assertIn("Short sentences", review)
        self.assertIn("星舟", review)
        self.assertIn("Skybridge", review)
        self.assertIn("Starboat carried 42 letters.", bodies)
        client.close.assert_awaited_once()

    def test_unreadable_style_during_request_preserves_candidate(self):
        self.enable()
        self.translated.write_text("Previous.")
        engine = self.translator([])

        def update(**kwargs):
            (self.work / styles.SETTINGS).write_text("{")
            return reply(translated_content="Starboat carried 42 letters.")

        with (
            patch.object(engine.client.chat.completions, "create", side_effect=update),
            self.assertRaises(storage.Conflict),
        ):
            engine.translate_chapter(2)
        self.assertEqual(self.translated.read_text(), "Previous.")
        self.assertEqual(
            next((self.root / ".pending").glob("*.txt")).read_text(),
            "Starboat carried 42 letters.",
        )

    def test_swapping_numbers_between_rows_keeps_entire_original(self):
        self.source.write_text("他收到了42封信。\n她收到了24封信。", encoding="utf-8")
        old = "He received 42 letters.\nShe received 24 letters."
        self.translated.write_text(old)
        for mod, key in [(refine, "revisions"), (retranslate, "translations")]:
            with self.subTest(module=mod.__name__):
                client = FakeClient(
                    [
                        reply(
                            **{
                                key: [
                                    {"row": 1, "text": "He received 24 letters."},
                                    {"row": 2, "text": "She received 42 letters."},
                                ]
                            }
                        )
                    ]
                )
                with patch.object(llm, "create_client", return_value=client):
                    code = mod.main(
                        [
                            "--dir",
                            str(self.work),
                            "--chapter",
                            "2",
                            "--rows",
                            "1-2",
                            "--retries",
                            "0",
                        ]
                    )
                self.assertEqual(code, mod.EXIT_PARTIAL)
                self.assertEqual(self.translated.read_text(), old)
        self.assertEqual(len(list((self.root / ".pending").glob("*.txt"))), 2)

    def test_initial_explicit_conflict_moves_to_pending(self):
        self.translated.write_text("Previous.")
        for draft in [
            reply(
                translated_content="Starship carried 42 letters.",
                new_fixed_terms={"星舟": "Starship"},
            ),
            reply(translated_content="Starboat carried 45 letters."),
        ]:
            engine = self.translator([draft])
            with self.assertRaises(storage.Conflict):
                engine.translate_chapter(2)
        self.assertEqual(self.translated.read_text(), "Previous.")
        self.assertEqual(len(list((self.root / ".pending").glob("*.txt"))), 2)

    def test_write_check_reuses_unchanged_glossaries_and_detects_atomic_replacement(
        self,
    ):
        path = self.work / "glossary_1.json"
        path.write_text(json.dumps({"fixed_terms": {"天桥": "Bridge"}}))
        stat = path.stat()
        store = glossary.GlossaryStore(str(self.work))
        self.assertEqual(store.merged_up_to(2)["fixed_terms"]["天桥"], "Bridge")
        with patch.object(
            glossary, "load_glossary_file", wraps=glossary.load_glossary_file
        ) as read:
            store.reset(keep_chapters=True)
            self.assertEqual(store.merged_up_to(2)["fixed_terms"]["天桥"], "Bridge")
            self.assertFalse(any(Path(c.args[0]) == path for c in read.call_args_list))
        replacement = self.work / "new.json"
        replacement.write_text(json.dumps({"fixed_terms": {"天桥": "Arcade"}}))
        os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        replacement.replace(path)
        store.reset(keep_chapters=True)
        self.assertEqual(store.merged_up_to(2)["fixed_terms"]["天桥"], "Arcade")

    def test_edit_during_model_call_preserves_previous_version(self):
        settings = self.enable()
        self.translated.write_text("Previous.")
        for item in ("style", "glossary"):
            engine = self.translator([])

            def update(item=item, **kwargs):
                if item == "style":
                    styles.configure(self.work, {**settings, "enabled": False})
                else:
                    self.fixed.write_text(json.dumps({"fixed_terms": {"星舟": "Ship"}}))
                return reply(translated_content="Starboat carried 42 letters.")

            with (
                patch.object(engine.client.chat.completions, "create", side_effect=update),
                self.assertRaises(storage.Conflict),
            ):
                engine.translate_chapter(2)
            self.assertEqual(self.translated.read_text(), "Previous.")
        self.assertEqual(len(list((self.root / ".pending").glob("*.txt"))), 2)

    def test_neighbors_are_not_requested_targets_or_proposal_input(self):
        self.enable()
        self.source.write_text("阿芸把铃抛向对岸。\n“接着！”\n守卫接住了铜铃。", encoding="utf-8")
        for mod, key in [(retranslate, "translations"), (refine, "revisions")]:
            with self.subTest(module=mod.__name__):
                self.translated.write_text('She threw it.\n"Here!"\nThe guard caught it.')
                client = FakeClient(
                    [
                        reply(terms=[]),
                        reply(
                            **{
                                key: [{"row": 2, "text": '"Catch!"', "reason": "clearer"}],
                                "new_fixed_terms": {"铜铃": "bell"},
                            }
                        ),
                    ]
                )
                with patch.object(llm, "create_client", return_value=client):
                    rc = mod.main(
                        [
                            "--dir",
                            str(self.work),
                            "--chapter",
                            "2",
                            "--rows",
                            "2",
                            "--rag",
                        ]
                    )
                self.assertEqual(rc, 0)
                first, second = client.chat.completions.calls
                proposal = first["messages"][1]["content"]
                main = second["messages"][1]["content"]
                self.assertNotIn("阿芸", proposal)
                self.assertNotIn("STYLEMARK", proposal)
                self.assertIn("接着", proposal)
                self.assertIn("STYLEMARK", main)
                self.assertIn("<same_chapter_context>", main)
                self.assertIn("阿芸", main)
                self.assertIn("The guard caught it.", main)
                target = main.split("<source_to_translate>", 1)[1].split(
                    "</source_to_translate>", 1
                )[0]
                self.assertNotIn("铜铃", target)
                self.assertIn("接着", target)
                self.assertEqual(
                    self.translated.read_text(),
                    'She threw it.\n"Catch!"\nThe guard caught it.',
                )
                self.assertFalse((self.work / "glossary_2.json").exists())

    def test_ignore_draft_omits_english_and_optional_flags_are_respected(self):
        self.enable()
        self.source.write_text("她回来了。\n她关上门。", encoding="utf-8")
        self.translated.write_text("She came home.\nShe shut the door.")
        client = FakeClient(
            [reply(revisions=[{"row": 2, "text": "She closed the door.", "reason": "direct"}])]
        )
        with patch.object(llm, "create_client", return_value=client):
            code = refine.main(
                [
                    "--dir",
                    str(self.work),
                    "--chapter",
                    "2",
                    "--rows",
                    "2",
                    "--no-style",
                    "--ignore-draft",
                    "--rag",
                    "--no-rag-ask",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(client.chat.completions.calls), 1)
        user = client.chat.completions.calls[0]["messages"][1]["content"]
        self.assertIn("她回来了", user)
        self.assertNotIn("She came home", user)
        self.assertNotIn("She shut", user)
        self.assertNotIn("STYLEMARK", user)

    def test_refine_batch_boundary_includes_same_chapter_neighbors(self):
        self.source.write_text(
            "\n".join(f"她收到了第{i}封信。" for i in range(1, 42)), encoding="utf-8"
        )
        self.translated.write_text("\n".join(f"She received letter {i}." for i in range(1, 42)))

        def batch(a, b):
            return reply(
                revisions=[
                    {"row": i, "text": f"She got letter {i}.", "reason": "simple"}
                    for i in range(a, b)
                ]
            )

        client = FakeClient([batch(1, 41), batch(41, 42)])
        with patch.object(llm, "create_client", return_value=client):
            self.assertEqual(refine.main(["--dir", str(self.work), "--chapter", "2"]), 0)
        self.assertEqual(len(client.chat.completions.calls), 2)
        user = client.chat.completions.calls[-1]["messages"][1]["content"]
        self.assertIn("第40封信", user)
        self.assertIn("第41封信", user)
        self.assertNotIn("第20封信", user)

    def test_reference_isolation_from_missing_intro_and_duplicate_sample(self):
        (self.work / "1_translated.txt").write_text("One short line.")
        (self.work / "0_translated.txt").write_text("The introduction.")
        self.assertFalse(context.anchor(self.work, 0, 1))
        self.assertNotIn("One short line", context.anchor(self.work, 2, 2, "One short line."))
        self.assertEqual(context.adjacent(self.work, 8, 2), "short line.")
        self.assertEqual(context.adjacent(self.work, 0, -1, future=True), self.source.read_text())

    def test_digits_and_chapter_number_normalization(self):
        self.assertIsNone(quality.numbers("Chapter 09: Hello").get("9"))
        self.assertEqual(
            quality.numbers("第09章 ３，０００枚"),
            quality.numbers("Chapter 9: 3000 coins"),
        )
        self.assertTrue(quality.risk("付42元", "Pay 24.", {}, {}))


class Retrieval(AgentCase):
    def write_cases(self):
        corpus = {i: [] for i in range(1, 12)}
        for term, query, gold, evidence, others in CASES:
            corpus[6].append(query)
            corpus[gold].append(evidence)
            for j, n in enumerate(others):
                corpus[n].append(
                    ["提起了{}。", "避开{}。", "想到{}。", "总算见到{}。"][j].format(term)
                )
        for n, paragraphs in corpus.items():
            (self.work / f"{n}_origin.txt").write_text("\n".join(paragraphs), encoding="utf-8")

    def test_labelled_passages_survive_top_three_and_rendering(self):
        self.write_cases()
        engine = rag.TermResearcher(str(self.work), scope="all", snippets_per_term=3)
        for term, query, gold, expected, _ in CASES:
            with self.subTest(term=term):
                findings = engine.research(query, {}, current_chapter=6, extra_terms=[term])
                snippets = next(item.snippets for item in findings if item.term == term)
                self.assertLessEqual(len(snippets), 3)
                self.assertIn(gold, [item.chapter for item in snippets])
                self.assertIn(expected, engine.render(findings))

    def test_every_reachable_gold_survives_single_direction_mode(self):
        self.write_cases()
        for scope in ("past", "future"):
            engine = rag.TermResearcher(str(self.work), scope=scope, snippets_per_term=3)
            correct = 0
            for term, query, gold, expected, _ in CASES:
                items = engine.research(query, {}, current_chapter=6, extra_terms=[term])
                eligible = (gold < 6) == (scope == "past")
                self.assertTrue(all(s.side == scope for item in items for s in item.snippets))
                self.assertEqual(expected in engine.render(items), eligible)
                correct += int(eligible)
            self.assertEqual(correct, 6)

    def test_short_local_queries_can_use_explicit_definitions_without_proposals(self):
        self.write_cases()
        engine = rag.TermResearcher(str(self.work), scope="all", snippets_per_term=3)
        hits = set()
        for term, query, gold, expected, _ in CASES:
            findings = engine.research(query, {}, current_chapter=6)
            rendered = engine.render(findings)
            if (
                any(
                    item.term == term and any(s.chapter == gold for s in item.snippets)
                    for item in findings
                )
                and expected in rendered
            ):
                hits.add(term)
        self.assertEqual(hits, {term for term, *_ in CASES})
        print(f"Single-mention queries, no model or glossary: {len(hits)}/{len(CASES)}")

    def test_scoped_definitions_refresh_and_do_not_override_fixed_names(self):
        prior = self.work / "1_origin.txt"
        prior.write_text("这件法器名为「海神之泪」。", encoding="utf-8")
        (self.work / "3_origin.txt").write_text("所谓碧云台，是天师的行宫。", encoding="utf-8")
        focus = "她带着海神之泪登上碧云台。"
        engine = rag.TermResearcher(str(self.work), scope="past")

        def lookup(glossary=None):
            return [item.term for item in engine.research(focus, glossary or {}, current_chapter=2)]

        self.assertEqual(lookup(), ["海神之泪"])
        self.assertEqual(lookup({"fixed_terms": {"海神之泪": "Sea God's Tear"}}), [])
        engine.scope = "future"
        self.assertEqual(lookup(), ["碧云台"])
        engine.scope = "all"
        self.assertCountEqual(lookup(), ["海神之泪", "碧云台"])
        prior.write_text("他平时也戴着海神之泪。", encoding="utf-8")
        self.assertEqual(lookup(), ["碧云台"])
        engine.scope = "past"
        self.assertEqual(lookup(), [])

    def test_past_hides_future_metadata_and_reuses_only_unchanged_chapters(self):
        prev = self.work / "1_origin.txt"
        prev.write_text("天桥是石拱桥。", encoding="utf-8")
        (self.work / "3_origin.txt").write_text("天桥将倒塌。天桥着火了。", encoding="utf-8")
        engine = rag.TermResearcher(str(self.work), scope="past")

        def lookup():
            return engine.research("我看见天桥。", {}, current_chapter=2, extra_terms=["天桥"])[0]

        first = lookup()
        self.assertEqual(first.chapters, [1])
        self.assertEqual(first.total, 2)
        self.assertNotIn("倒塌", engine.render([first]))
        prev.write_text("天桥是酒店的代号。", encoding="utf-8")
        self.assertIn("酒店", lookup().snippets[0].text)

    def test_zero_budget_and_escaped_attribute(self):
        item = rag.TermResearch(
            term="小舟", source="contextual", existing={'地名"或街区': "Harbor & pier"}
        )
        for budget in [0, 5, 170, 200, 260, 300, 800]:
            engine = rag.TermResearcher(str(self.work), budget=budget)
            xml = engine.render([item])
            self.assertLessEqual(len(xml), budget)
            if xml:
                ElementTree.fromstring(xml)
        self.assertIn("&quot;", xml)


if __name__ == "__main__":
    unittest.main(verbosity=2)
