"""Private, ordered checkpoints for the current book's unfinished summary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import storage, summary_reply, text

# At most 2,047 notes, each under 3,600 bytes including its JSON wrapper.
_MAX_BYTES = 8 * 1024**2


class Error(ValueError):
    """Safe to display to the reader and in task logs."""


def _digest(value):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def check_note(note, limit):
    size = len(json.dumps(note, ensure_ascii=False, separators=(",", ":")).encode())
    if size + 1 > limit:
        raise summary_reply.InvalidReply("阶段摘要过长，无法放入下一轮合并请求")


class Checkpoint:
    """One contiguous prefix of the deterministic read/reduce schedule.

    The caller identifies a plan by source, provider, model, prompts and limits.
    Only validated notes enter the file. A new plan replaces a different one
    only after its first successful step, never on a preview or a failed request.
    """

    def __init__(self, work: Path, identity, inputs, calls, limit):
        self.work, self.identity = work, identity
        self.key = _digest(inputs)
        self.limit = limit
        self.notes = []
        self.corrupt = False
        self._revision = None
        if calls == 1:
            return
        try:
            with storage.locked():
                path = self._path()
                self._revision = self._stat(path)
                if self._revision is None:
                    return
                if self._revision[2] > _MAX_BYTES:
                    raise Error(
                        "总结断点文件过大，请检查 .covers/summary-progress.json"
                    )
                raw = path.read_bytes()
        except OSError:
            raise Error("无法读取总结断点，请检查作品目录权限") from None
        try:
            data = json.loads(raw)
            notes = data["notes"]
            if not isinstance(notes, list) or not 0 < len(notes) < 2048:
                raise ValueError
            if data["checksum"] != _digest([data["key"], notes]):
                raise ValueError
            if data["key"] != self.key:
                return
            if len(notes) >= calls:
                raise ValueError
            for value in notes:
                note = summary_reply.validate({"summary": value}, False)
                check_note(note, limit)
                self.notes.append(note)
        except (KeyError, ValueError, TypeError, RecursionError):
            self.notes.clear()
            self.corrupt = True

    def _path(self):
        folder = self.work / ".covers"
        path = folder / "summary-progress.json"
        info = self.work.stat()
        if self.work.is_symlink() or (info.st_dev, info.st_ino) != self.identity:
            raise Error("作品已移动，请刷新工作台")
        if folder.is_symlink() or path.is_symlink():
            raise Error("封面目录和总结断点不能是符号链接")
        return path

    @staticmethod
    def _stat(path):
        try:
            stat = path.stat()
        except FileNotFoundError:
            return None
        if not path.is_file():
            raise Error("总结断点必须是普通文件")
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

    def append(self, note):
        values = [item["summary"] for item in self.notes] + [note["summary"]]
        data = {
            "key": self.key,
            "notes": values,
            "checksum": _digest([self.key, values]),
        }
        try:
            with storage.locked():
                path = self._path()
                if self._stat(path) != self._revision:
                    raise Error("总结断点已变更，请刷新后再试")
                path.parent.mkdir(mode=0o700, exist_ok=True)
                text.write_text_atomic(
                    str(path), json.dumps(data, ensure_ascii=False), mode=0o600
                )
                self._revision = self._stat(path)
        except OSError:
            raise Error(
                "无法保存总结断点，已停止。请检查可用磁盘空间和作品目录权限"
            ) from None
        self.notes.append(note)

    def clear(self):
        if not self.notes:
            return
        with storage.locked():
            path = self._path()
            if self._stat(path) == self._revision:
                path.unlink(missing_ok=True)
