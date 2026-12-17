"""Read-only, book-scoped manuscript lookups for a review task."""

from __future__ import annotations

import os
import re
import stat
from itertools import islice
from pathlib import Path

from . import align, evidence, memory, rag, semantic, storage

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
        self.last_mode = None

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
            or scope not in ("all", "past", "current", "future", "through")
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
                or (scope == "through" and n <= chapter)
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

    def _localize(self, number, snippet):
        """Encoder passages can join lines and insert spaces at sentence breaks.

        Match against the source again, returning *only* original paragraphs.
        Vector text, normalized snippets and synthetic separators are not evidence.
        """
        lines = self.lines[number]
        compact = ["".join(line.split()) for line in lines]
        target = "".join(snippet.split())
        start = "".join(compact).find(target)
        if not target or start < 0:
            return
        end = start + len(target)
        for pos, (line, plain) in enumerate(zip(lines, compact), 1):
            if start < len(plain):
                at = 0
                if start > 0 and len(line) > _WIDTH:
                    at = next(islice(re.finditer(r"\S", line), start, None)).start()
                yield _row(number, pos, line, at)
            start -= len(plain)
            end -= len(plain)
            if end <= 0:
                break

    def _vectors(self, query, numbers):
        # Normally semantic.rank excludes the chapter being translated.
        # Here the requested scope is already filtered and may include it.
        try:
            ranked, _ = semantic.rank(
                self.work, [(n, self.raw[n]) for n in numbers], query, -1, "all"
            )
            candidates = semantic.choose(ranked, query, [])
        except storage.Conflict:
            raise
        except Exception:  # noqa: BLE001 - optional runtimes use vendor-specific errors
            # Like translation RAG, keep lexical retrieval working even if the
            # optional local inference runtime or index is unavailable.
            return []
        return [
            row
            for number, snippet in candidates
            if number in numbers
            for row in self._localize(number, snippet)
        ]

    def _lexical(self, query, numbers):
        # Use the translation retriever's Chinese term and evidence ranking
        # routines, retaining the paragraph coordinate rather than rendering XML.
        terms = rag._ngram_counts(query, max_len=2)
        pattern = re.compile("|".join(map(re.escape, terms))) if terms else None
        intentions = evidence.intentions(query)
        clues = {term: rag._clues(query, term) for term in (*terms, query)}
        hits = []
        for number in numbers:
            for pos, line in enumerate(self.lines[number], 1):
                at = line.find(query)
                exact = at >= 0
                term = query
                if not exact:
                    match = pattern.search(line) if pattern else None
                    if not match:
                        continue
                    at, term = match.start(), match[0]
                center = rag._snippet_around(line, at, len(term), 100)
                score, _ = evidence.candidate(
                    line,
                    at,
                    term,
                    center,
                    intentions,
                    rag._clues,
                    clues[term],
                    100,
                )
                hits.append(
                    (exact, score + rag._snippet_priority(center), number, pos, at)
                )
        # Stable ties retain chapter proximity, then source order.
        hits.sort(key=lambda hit: hit[:2], reverse=True)
        for _, _, number, pos, at in hits:
            yield _row(number, pos, self.lines[number][pos - 1], at)

    def rag(self, query, *, chapter, scope="all", offset=0):
        """Retrieve paraphrases locally and supplement with lexical matches."""
        numbers = self._scope(query, chapter, scope, offset)
        query = query.strip()
        for number in numbers:
            self._load(number)
        matches = self._vectors(query, numbers)
        self.last_mode = "semantic" if matches else "lexical"
        seen = {(r["chapter"], r["paragraph"]) for r in matches}
        for row in self._lexical(query, numbers):
            if (row["chapter"], row["paragraph"]) not in seen:
                matches.append(row)
                if len(matches) >= offset + _PAGE:
                    break
        self.verify()
        return matches[offset : offset + _PAGE]
