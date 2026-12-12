"""Shared write boundary for the CLI subprocesses and the threaded web panel.

Hold the lock only for local file operations. Model calls run outside it and
must revalidate the chapter before committing a result.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import config, text

_mutex = threading.RLock()
_local = threading.local()


class Conflict(Exception):
    """The user should reload or manually merge before retrying."""


@contextmanager
def locked():
    """Serialize read/modify/write, including between server and CLI processes."""
    with _mutex:
        if getattr(_local, "held", False):
            yield
            return
        # All panel jobs run from the same installation, even for an external
        # NOVELKIT_WORKSPACE. A read-only checkout needs no lockfile on POSIX.
        if os.name == "nt":
            import msvcrt
            folder = config.PROJECT_ROOT / "log"
            folder.mkdir(exist_ok=True)
            fd = os.open(folder / "write.lock", os.O_RDWR | os.O_CREAT)
        else:
            import fcntl
            fd = os.open(config.PROJECT_ROOT, os.O_RDONLY)
        try:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX)
            _local.held = True
            yield
        finally:
            _local.held = False
            os.close(fd)


def backup(target: Path) -> str:
    """Missing files require no backup. All other failures abort the caller."""
    try:
        previous = target.read_bytes()
    except FileNotFoundError:
        return ""
    folder = target.parent / ".backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = folder / f"{target.name}.bak-{stamp}-{uuid.uuid4().hex[:8]}"
    # Backups and conflict files may contain private manuscripts.
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(previous)
        handle.flush()
        os.fsync(handle.fileno())
    return str(dest.relative_to(target.parent))


def replace(target: Path, content: str) -> str:
    """Caller holds locked(). Back up before the atomic rename."""
    saved = backup(target)
    text.write_text_atomic(str(target), content)
    return saved


def replace_many(files: dict[Path, str]) -> None:
    """任何一个旧文件无法备份时，整批都不开始写。单文件采用原子替换。"""
    with locked():
        for path in files:
            backup(path)
        for path, content in files.items():
            text.write_text_atomic(str(path), content)


def version(work: Path, number: int) -> str:
    """Bind selection to the directory and both files, including missing vs empty."""
    if not work.is_dir():
        raise Conflict("作品已删除或改名，请刷新作品列表")
    info = work.stat()
    h = hashlib.sha256(f"{info.st_dev}:{info.st_ino}:{number}".encode())
    for side in ("origin", "translated"):
        try:
            data = (work / f"{number}_{side}.txt").read_bytes()
        except FileNotFoundError:
            h.update(b"-")
        else:
            h.update(b"+" + hashlib.sha256(data).digest())
    return h.hexdigest()


def check_version(work: Path, number: int, expected: str | None = None) -> str:
    actual = version(work, number)
    if expected is not None and expected != actual:
        raise Conflict("原文或译文已变更，请先保留草稿并重新载入章节")
    return actual


def keep_pending(work: Path, number: int, content: str, reason: str, *, expected=None) -> None:
    # Never recreate a deleted/renamed work or put a conflict into another book.
    token = uuid.uuid4().hex[:12]
    path = work.parent / ".pending" / f"{work.name}-{number}-{token}.txt"
    if path.parent.is_symlink():
        raise Conflict(f"{reason}，待合并目录不能是符号链接，未写入文件")
    path.parent.mkdir(mode=0o700, exist_ok=True)
    text.write_text_atomic(str(path), content, mode=0o600)
    # Only results made against the current chapter can be offered for acceptance.
    # Never attach a stale draft to another work that reused this directory name.
    if expected and work.is_dir() and not (work / '.review').is_symlink() and version(work, number) == expected:
        meta = work / ".review" / f"{number}-{token}.json"
        meta.parent.mkdir(mode=0o700, exist_ok=True)
        data = {"reason": reason, "version": expected, "file": path.name,
                "hash": hashlib.sha256(path.read_bytes()).hexdigest()}
        text.write_text_atomic(str(meta), json.dumps(data, ensure_ascii=False), mode=0o600)
    raise Conflict(f"{reason}，未覆盖原文件。待合并结果已保存到 {path}")


@contextmanager
def translation_commit(work: Path, number: int, expected: str, content: str):
    with locked():
        try:
            check_version(work, number, expected)
        except Conflict as exc:
            keep_pending(work, number, content, str(exc))
        replace(work / f"{number}_translated.txt", content)
        # Metadata depends on this exact revision. Keep its writes in the lock.
        yield
