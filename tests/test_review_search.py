"""Read-only review retrieval uses live sources and stable paragraph coordinates."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import memory, review_search, storage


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
