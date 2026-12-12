"""作品目录级操作：重命名、删除（移入回收站）。

为什么单独一个模块
------------------
作品名就是目录名，改名/删除都属于**破坏性**操作，规则要与「导入 EPUB」完全一致
（`import_epub` 也复用这里的 `valid_work_name`），所以集中在同一处，避免两套校验。

安全约定
--------
* 删除不是真删：整个目录**移动**到工作区根的 `.trash/`（带时间戳），随时能捞回来；
* 重命名在同一父目录内原子完成；
* 目标名已存在时直接拒绝，不做任何写入。
"""

from __future__ import annotations

import datetime
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

from .library import _NON_WORK_DIRS
from . import snippets

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

TRASH_DIRNAME = ".trash"

_BAD_NAME = re.compile(r"[\\/:*?\"<>|\x00-\x1f]")


class WorkError(Exception):
    """参数/状态不合法，调用方据此返回 400。"""


SAMPLE_NAME = "云海来信"
_SAMPLE = _ROOT / "docs" / "examples" / SAMPLE_NAME
_SAMPLE_FILES = ("1_origin.txt", "1_translated.txt", "2_origin.txt", "glossary.json")


def has_sample() -> bool:
    return all((_SAMPLE / filename).is_file() for filename in _SAMPLE_FILES)


def import_sample(root: Path) -> Dict[str, Any]:
    """只复制随项目提供的四份示例文件，不接受客户端路径。"""
    if not has_sample():
        raise WorkError("安装目录中缺少示例文件")
    target = root / SAMPLE_NAME
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix=".sample-") as temp:
            staging = Path(temp) / SAMPLE_NAME
            staging.mkdir()
            for filename in _SAMPLE_FILES:
                (staging / filename).write_bytes((_SAMPLE / filename).read_bytes())
            if target.exists() or target.is_symlink():
                raise FileExistsError
            staging.rename(target)
    except FileExistsError:
        raise
    except OSError as exc:
        raise WorkError(f"无法导入示例：{exc}") from exc
    return {"ok": True, "work": SAMPLE_NAME}


def valid_work_name(name: str) -> bool:
    """作品名就是目录名：允许中文等任何语言的字符，只挡路径分隔符与控制字符。"""
    name = (name or "").strip()
    if not name or name.startswith(".") or name in _NON_WORK_DIRS:
        return False
    if len(name) > 64:
        return False
    return not _BAD_NAME.search(name)


def _move(work_dir: Path, target: Path, root: Path) -> None:
    work_dir.rename(target)
    try:
        snippets.move_work(work_dir.name, str(target.relative_to(root.resolve())))
    except OSError:
        target.rename(work_dir)
        raise


def rename(work_dir: Path, new_name: str, *, root: Path) -> Dict[str, Any]:
    """把作品目录改名为 new_name（同目录下）。"""
    new_name = (new_name or "").strip()
    if not valid_work_name(new_name):
        raise WorkError("请避开空名称、保留目录名及 / \\ : * ? \" < > | 等字符")
    if new_name == work_dir.name:
        return {"ok": True, "unchanged": True, "work": work_dir.name, "old": work_dir.name}

    target = (root / new_name).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:                              # pragma: no cover
        raise WorkError("非法的作品名") from exc
    if target.exists():
        raise WorkError(f"「{new_name}」已经存在，换一个名字")

    try:
        _move(work_dir, target, root)
    except OSError as exc:
        raise WorkError(f"改名失败：{exc}") from exc
    return {"ok": True, "work": new_name, "old": work_dir.name, "unchanged": False}


def delete(work_dir: Path, *, root: Path) -> Dict[str, Any]:
    """把整部作品移入工作区根的 .trash/（不直接删，随时可恢复）。"""
    trash = root / TRASH_DIRNAME
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = trash / f"{work_dir.name}-{stamp}"
    counter = 1
    while target.exists():
        counter += 1
        target = trash / f"{work_dir.name}-{stamp}-{counter}"
    try:
        _move(work_dir, target.resolve(), root)
    except OSError as exc:
        raise WorkError(f"移入回收站失败：{exc}") from exc
    try:
        rel = str(target.relative_to(root))
    except ValueError:                                     # pragma: no cover
        rel = str(target)
    return {"ok": True, "work": work_dir.name, "trash_path": rel,
            "files": sum(1 for _ in target.rglob("*") if _.is_file())}
