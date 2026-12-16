"""Replay the 33/166 failure with synthetic chapters and an offline chat client."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import cover_summary


def _write_book(work):
    # The first 32 chunks span 127 chapters. Chunk 33 contains 8,769 characters
    # in chapters 128–131 (25,711 UTF-8 bytes including the compact JSON wrapper).
    lengths = (
        [2874] * 3
        + [2129] * 124
        + [2192, 2192, 2192, 2193]
        + [2129] * 452
        + [1704, 1703, 1703, 1703, 1703] * 3
    )
    for chapter, size in enumerate(lengths, 1):
        prefix = "书稿私文" + ("A" * 350 + "é" if chapter == 128 else "")
        (work / f"{chapter}_origin.txt").write_text(
            prefix.ljust(size, "字"), encoding="utf-8"
        )


class _Editor:
    def __init__(self, *, fail=False):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self.fail = fail
        self.calls = 0
        self.chunks = []

    def create(self, *, messages, **kwargs):
        self.calls += 1
        records = json.loads(messages[1]["content"])
        if "chapter" in records[0]:
            chapters = [item["chapter"] for item in records]
            self.chunks.append(chapters)
            # One unique Chinese character per chunk lets us check every merge.
            content = json.dumps({"summary": chr(0x4E00 + chapters[0])})
            if self.fail and chapters[0] == 128:
                content = '{"summary":"模型私文"'
        else:
            merged = "".join(item["summary"] for item in records)
            content = json.dumps({"summary": merged, "brief": "山间明月"})
        message = SimpleNamespace(content=content)
        choice = SimpleNamespace(message=message, finish_reason="stop")
        return SimpleNamespace(choices=[choice])


class LongSummaryTests(unittest.TestCase):
    def test_resume_at_failed_chunk_without_losing_the_first_32_notes(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work = Path(temp.name)
        _write_book(work)
        settings = {"model": "deepseek-flash", "profile_id": "offline"}
        plan = cover_summary.plan(work, **settings)
        self.assertEqual((plan["chapters"], plan["chars"]), (598, 1_269_243))
        self.assertEqual((plan["chunks"], plan["calls"]), (149, 166))
        logs = []
        job = dict(settings, version=plan["version"], progress=logs.append)

        first = _Editor(fail=True)
        with self.assertRaises(cover_summary.Error) as failed:
            cover_summary.summarize(work, client=first, **job)
        self.assertEqual(first.calls, 32 + 3)
        self.assertEqual(first.chunks[32:], [[128, 129, 130, 131]] * 3)
        self.assertEqual(cover_summary.plan(work, **settings)["completed"], 32)

        second = _Editor()
        result = cover_summary.summarize(work, client=second, **job)
        self.assertEqual(second.calls, 134)
        self.assertEqual(second.chunks[0], first.chunks[-1])
        chunks = first.chunks[:32] + second.chunks
        self.assertEqual([n for chunk in chunks for n in chunk], list(range(1, 599)))
        expected = "".join(chr(0x4E00 + chunk[0]) for chunk in chunks)
        self.assertEqual(result["summary"], expected)
        self.assertEqual(result["brief"], "山间明月")
        self.assertEqual(cover_summary.plan(work, **settings)["completed"], 0)
        diagnostics = str(failed.exception) + "".join(logs)
        self.assertNotIn("书稿私文", diagnostics)
        self.assertNotIn("模型私文", diagnostics)


if __name__ == "__main__":
    unittest.main()
