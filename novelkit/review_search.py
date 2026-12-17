"""Read-only, book-scoped manuscript lookups for a review task."""

from __future__ import annotations

import os
import re
import stat
from itertools import islice
from pathlib import Path

from . import align, memory, storage

_FILE = re.compile(r"(0|[1-9][0-9]{0,8})_origin\.txt")
_CHANGED = "审核期间作品或原文已变化，请重新估算后继续"
_PAGE = 8
_WIDTH = 320


def _number(value, minimum=0, maximum=999_999_999):
    if type(value) is not int or not minimum <= value <= maximum:
        raise memory.MemoryInputError("请检查原文章号、段号或查阅范围")


def _revision(info):
    if not stat.S_ISREG(info.st_mode):
        raise storage.Conflict("审核只可读取本书的普通原文文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _snapshot(work):
    try:
        info = work.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise storage.Conflict("审核作品目录不可用")
        with os.scandir(work) as files:
            sources = {
                int(m[1]): _revision(entry.stat(follow_symlinks=False))
                for entry in files
                if (m := _FILE.fullmatch(entry.name))
            }
        return (info.st_dev, info.st_ino), sources
    except OSError as exc:
        raise storage.Conflict(_CHANGED) from exc


def _row(chapter, paragraph, line, at=0):
    # Keep the hit inside a literal unmodified substring, even on very long lines.
    start = max(0, min(at - 96, len(line) - _WIDTH))
    return {
        "chapter": chapter,
        "paragraph": paragraph,
        "text": line[start : start + _WIDTH],
    }


class Corpus:
    """A pinned set of canonical chapter files. Load each needed chapter only once."""

    def __init__(self, work):
        self.work = Path(work).absolute()
        self.identity, self.files = _snapshot(self.work)
        self.raw = {}
        self.lines = {}

    def verify(self):
        if _snapshot(self.work) != (self.identity, self.files):
            raise storage.Conflict(_CHANGED)

    def _load(self, number):
        if number not in self.raw:
            path = self.work / f"{number}_origin.txt"
            try:
                # Check the descriptor before consuming content. The initial
                # directory scan alone cannot prevent a concurrent replacement.
                with path.open(encoding="utf-8") as stream:
                    if _revision(os.fstat(stream.fileno())) != self.files[number]:
                        raise storage.Conflict(_CHANGED)
                    raw = stream.read()
            except (OSError, UnicodeError) as exc:
                raise storage.Conflict("审核原文不可用，请核对作品和编码") from exc
            self.raw[number] = raw
            self.lines[number] = align.split_paragraphs(raw)
        return self.lines[number]

    def _scope(self, query, chapter, scope, offset):
        _number(chapter)
        _number(offset)
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 120
            or not query.isprintable()
            or scope not in ("all", "past", "current", "future")
        ):
            raise memory.MemoryInputError("请检查原文查询词和检索范围")
        self.verify()
        return sorted(
            (
                n
                for n in self.files
                if scope == "all"
                or (scope == "current" and n == chapter)
                or (scope == "past" and n < chapter)
                or (scope == "future" and n > chapter)
            ),
            key=lambda n: (abs(n - chapter), n),
        )

    def read(self, chapter, paragraph, *, radius=5):
        """Address a 1-based non-empty source paragraph, never a translation row."""
        _number(chapter)
        _number(paragraph, 1)
        _number(radius, 0, 20)
        self.verify()
        if chapter not in self.files:
            return []
        lines = self._load(chapter)
        self.verify()
        if paragraph > len(lines):
            return []
        return [
            _row(chapter, p, lines[p - 1])
            for p in range(
                max(1, paragraph - radius), min(len(lines), paragraph + radius) + 1
            )
        ]

    def search(self, query, *, chapter, scope="all", offset=0):
        """Literal, paginated search in the current chapter then nearest chapters."""
        numbers = self._scope(query, chapter, scope, offset)
        query = query.strip()
        hits = (
            _row(number, p, line, pos)
            for number in numbers
            for p, line in enumerate(self._load(number), 1)
            if (pos := line.find(query)) >= 0
        )
        result = list(islice(hits, offset, offset + _PAGE))
        self.verify()
        return result
