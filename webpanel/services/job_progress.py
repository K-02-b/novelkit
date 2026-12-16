"""User-facing progress shared by task snapshots and live events."""

from __future__ import annotations

import re

_COLOR = re.compile(r"\x1b\[[0-9;]*m")
# A child process may repeat server paths or include the raw provider response
# inside an otherwise useful CLI message. Keep those details in the local log.
_PRIVATE = re.compile(
    r"""(?:^|[\s:：="'(])(?:[a-z]:[\\/]|[\\/]\S|\.{1,2}[\\/])"""
    r"|https?://|\bBearer\s|\bsk-[\w-]+|\bapi[_ -]?key\s*[:=]|[{]|--[a-z]",
    re.IGNORECASE,
)
_NOISE = (
    "[面板] 任务",
    "[面板] 命令",
    "[面板] 工作目录",
    "工作目录",
    "[错误]   失败章节",  # Duplicate summary of the per-chapter errors.
    "模型: ",
    "模型报告的用量",
    "[DEBUG]",
    "Traceback ",
    'File "',
    "===",
    "---",
    "tokens:",
)


def _message(line: str) -> str:
    line = _COLOR.sub("", line)
    if line.startswith("    ") or re.match(r"^[\w.]+(?:Error|Exception):", line):
        return ""  # traceback source and exception payloads
    line = line.strip().removeprefix("[提示] ").removeprefix("[完成] ")
    if not line or line.startswith(_NOISE):
        return ""
    if line.startswith("== 第 "):
        line = line.strip("= ")
    line = line.removeprefix("[面板] ").replace("按 --allow-term-changes", "按设置")
    if "待合并结果已保存到 " in line:
        line = (
            line.partition("待合并结果已保存到 ")[0]
            + "待合并结果已保存到工作区 .pending 目录。"
        )
    if _PRIVATE.search(line):
        if line.startswith(("[警告]", "[错误]")) or "失败" in line:
            code = re.search(r"(?:Error code: |HTTP )(\d{3})\b", line)
            if code:
                return f"模型服务返回 HTTP {code[1]}，请检查服务配置和额度。"
            return "操作遇到问题，请查看服务器任务日志。"
        return ""
    # Skip raw stack frames, arguments and diagnostics. Keep short, plain
    # status lines emitted by scripts that do not use the CLI's Chinese labels.
    if not re.search(r"[\u3400-\u9fff]", line) and not re.fullmatch(r"[\w -]+", line):
        return ""
    return line[:300]


def render(output: str) -> str:
    return "".join(
        f"{line}\n" for raw in output.splitlines() if (line := _message(raw))
    )
