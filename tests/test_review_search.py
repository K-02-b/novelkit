"""Read-only review retrieval uses live sources and stable paragraph coordinates."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import memory, review_search, semantic, storage


class ReviewCorpus(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name) / "雾灯"
        self.work.mkdir()
        self.earlier = self.write(0, "序幕\n\n沈心在海边。")
        self.chapter = self.write(
            36, "\n\n【玩家id——沈心】\n【等级：39】\n\n 【职业：圣剑士】 \n"
        )
        self.later = self.write(120, "沈心终于回到港口。")
        for name in (
            "036_origin.txt",
            "-1_origin.txt",
            "36_translated.txt",
            "memory.json",
        ):
            (self.work / name).write_text("沈心。", encoding="utf-8")
        self.corpus = review_search.Corpus(self.work)

    def write(self, n, text):
        path = self.work / f"{n}_origin.txt"
        path.write_text(text, encoding="utf-8")
        return path

    def test_sparse_chapters_with_prologue_and_blank_lines(self):
        before = set(self.work.iterdir())
        for scope, expected in [
            ("past", [(0, 2)]),
            ("future", [(120, 1)]),
            ("current", [(36, 1)]),
            ("all", [(36, 1), (0, 2), (120, 1)]),
        ]:
            with self.subTest(scope=scope):
                rows = self.corpus.search("沈心", chapter=36, scope=scope)
                self.assertEqual(
                    [(r["chapter"], r["paragraph"]) for r in rows], expected
                )
        self.assertEqual(
            self.corpus.read(36, 3, radius=1),
            [
                {"chapter": 36, "paragraph": 2, "text": "【等级：39】"},
                {"chapter": 36, "paragraph": 3, "text": "【职业：圣剑士】"},
            ],
        )
        self.assertFalse(self.corpus.read(36, 4))
        self.assertFalse(self.corpus.read(37, 1))
        self.assertEqual(before, set(self.work.iterdir()))

    def test_long_lines_use_literal_matching_and_stable_pagination(self):
        line = "风" * 500 + "海.*鸟" + "浪" * 200
        self.write(7, "\n".join([line] * 12))
        corpus = review_search.Corpus(self.work)
        first = corpus.search("海.*鸟", chapter=7)
        rest = corpus.search("海.*鸟", chapter=7, offset=len(first))
        self.assertEqual([row["paragraph"] for row in first + rest], list(range(1, 13)))
        self.assertFalse(corpus.search("风.*浪", chapter=7))
        self.assertIn("海.*鸟", first[0]["text"])
        self.assertIn(first[0]["text"], line)
        self.assertLessEqual(len(first[0]["text"]), 320)

    def test_selected_sources_are_cached_and_rechecked(self):
        self.corpus.search("沈心", chapter=36, scope="past")
        with patch.object(Path, "open", side_effect=AssertionError):
            self.corpus.read(0, 2)
            self.corpus.search("海", chapter=36, scope="past")
        self.write(0, "序幕\n\n沈心在山边。")
        with self.assertRaises(storage.Conflict):
            self.corpus.read(0, 2)
        corpus = review_search.Corpus(self.work)
        self.write(4, "新章节")
        with self.assertRaises(storage.Conflict):
            corpus.verify()

    def test_symlinks_and_invalid_queries_are_rejected(self):
        for args in [
            {"query": "无", "scope": "?"},
            {"query": " "},
            {"query": "难\n题"},
            {"query": "难", "offset": True},
        ]:
            with self.assertRaises(memory.MemoryInputError):
                self.corpus.search(chapter=36, **args)
        for args in [("../36", 3), (36, -1), (True, 1), (1, 1, 21)]:
            with self.assertRaises(memory.MemoryInputError):
                self.corpus.read(*args[:2], radius=args[2] if len(args) > 2 else 1)
        link = self.work.parent / "link"
        link.symlink_to(self.work, target_is_directory=True)
        with self.assertRaises(storage.Conflict):
            review_search.Corpus(link)
        self.chapter.unlink()
        self.chapter.symlink_to(self.later)
        with self.assertRaises(storage.Conflict):
            self.corpus.search("沈心", chapter=36)
        with self.assertRaises(storage.Conflict):
            review_search.Corpus(self.work)

    def test_lexical_fallback_works_with_no_model_or_no_index(self):
        for error in [
            semantic.SemanticError("not installed"),
            RuntimeError("unavailable"),
        ]:
            with (
                self.subTest(error=error),
                patch.object(semantic, "rank", side_effect=error),
            ):
                rows = self.corpus.rag("沈心的职业", chapter=36, scope="through")
                self.assertEqual(self.corpus.last_mode, "lexical")
                self.assertIn("【职业：圣剑士】", [r["text"] for r in rows])
                self.assertEqual({r["chapter"] for r in rows}, {0, 36})
                earlier = self.corpus.search("沈心", chapter=36, scope="through")
                self.assertEqual([r["chapter"] for r in earlier], [36, 0])
                self.assertNotIn(120, self.corpus.raw)
        self.assertFalse((self.work / semantic.CACHE).exists())

    def test_ranked_passages_use_real_paragraphs_and_source_scope(self):
        # The vector segment spans 3 separate source paragraphs.
        passage = "【玩家id——沈心】 【等级：39】 【职业：圣剑士】"
        with patch.object(
            semantic, "rank", return_value=([(0.90, 36, passage)], 0)
        ) as rank:
            rows = self.corpus.rag("冒险家如何转职", chapter=36, scope="current")
        self.assertEqual([x[0] for x in rank.call_args.args[1]], [36])
        self.assertEqual(self.corpus.last_mode, "semantic")
        self.assertEqual(rows, self.corpus.read(36, 2))
        with patch.object(
            semantic, "rank", return_value=([(0.95, 120, "沈心终于回到港口。")], 0)
        ):
            self.assertFalse(
                self.corpus.rag("冒险家如何转职", chapter=36, scope="through")
            )
        with patch.object(
            semantic, "rank", return_value=([(0.95, 36, "无法定位的旧文本")], 0)
        ):
            self.assertFalse(self.corpus.rag("冒险家如何转职", chapter=36, scope="all"))

    def test_source_change_during_vector_query_invalidates_results(self):
        def change(*args):
            self.write(120, "已经改写。")
            return [], 1

        with (
            patch.object(semantic, "rank", side_effect=change),
            self.assertRaises(storage.Conflict),
        ):
            self.corpus.rag("改写", chapter=36)

    @unittest.skipUnless(os.getenv("NOVELKIT_EMBEDDING_DIR"), "optional local BGE")
    def test_real_bge_paraphrase_and_stale_vector_fallback(self):
        line = "她从小听不见声音，遇事只会比画手势。"
        query = "女孩从出生起就耳聋，平常靠手语交流。"
        self.write(4, line)
        semantic.build(self.work, lambda msg: None)
        corpus = review_search.Corpus(self.work)
        self.assertFalse(corpus.search(query, chapter=5))
        self.assertEqual(
            corpus.rag(query, chapter=5, scope="past"),
            [{"chapter": 4, "paragraph": 1, "text": line}],
        )
        self.assertEqual(corpus.last_mode, "semantic")
        self.write(4, "已经换成别的故事。")
        updated = review_search.Corpus(self.work)
        self.assertFalse(updated.rag(query, chapter=5, scope="past"))
        self.assertEqual(updated.last_mode, "lexical")
