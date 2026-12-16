"""Diagnostics stay in the server log, including across SSE reconnects."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from webpanel.services import job_progress, jobs


class JobProgressTests(unittest.TestCase):
    def test_recent_is_bounded_newest_first_and_does_not_read_logs(self):
        order = [str(i) for i in range(12)]
        records = {
            key: {
                "id": key,
                "kind": "observe",
                "label": "全书分析",
                "started": "10:30",
                "ended": None if key == "11" else "10:31",
                "state": "running" if key == "11" else "done",
                "returncode": None if key == "11" else 0,
                "log_path": "/private",
                "_process": object(),
            }
            for key in order
        }
        with (
            patch.object(jobs, "_ORDER", order),
            patch.object(jobs, "_JOBS", records),
            patch.object(jobs, "log_tail") as read,
        ):
            recent = jobs.recent()
            self.assertEqual([item["id"] for item in recent], order[:1:-1])
            self.assertEqual(recent[0]["state"], "running")
            for item in recent:
                self.assertTrue({"log", "log_path", "_process"}.isdisjoint(item))
            read.assert_not_called()
            order.clear()
            self.assertEqual(jobs.recent(), [])

    def test_user_progress_and_recovery_without_stack_or_provider_payload(self):
        output = """[提示] 工作目录: /srv/novelkit/works/海
== 第 2 章 [1/3] ==
[警告] 第 2 章译文仍残留中文 1 处，行号: 4
[错误] 第 2 章失败: 原文已修改，未覆盖原文件。待合并结果已保存到 /srv/works/.pending/draft.txt
[错误] 第 3 章失败: Error code: 401 - {'error': 'API key sk-example'}
[错误] 无法读取目录 C:\\private\\manuscript
Traceback (most recent call last):
  File "/srv/worker.py", line 3, in main
    raise ValueError("内部细节")
ValueError: 内部细节
分段阅读（2/3）失败：模型输出被截断（length）。已保存 1/3 步，可从第 2 步继续
"""
        progress = job_progress.render(output)
        for expected in (
            "第 2 章 [1/3]",
            "行号: 4",
            "原文已修改",
            ".pending",
            "HTTP 401",
            "length",
            "1/3 步",
        ):
            self.assertIn(expected, progress)
        for hidden in (
            "/srv",
            "private",
            "draft.txt",
            "sk-example",
            "Traceback",
            "内部细节",
            "ValueError",
        ):
            self.assertNotIn(hidden, progress)

    def test_split_characters_filtered_offsets_and_reconnect(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "job.log"
            header = "[面板] 命令: python\n不应显示的多行参数\n".encode()
            work = {
                "state": "running",
                "log_path": str(path),
                "_output_start": len(header),
            }
            with patch.dict(jobs._JOBS, {"a": work}):
                first = "[1/2] 分析第 1 章\n".encode()
                path.write_bytes(header + first[:-2])
                initial = jobs.log_read("a", offset=-1)
                self.assertEqual(initial["text"], "")
                self.assertEqual(initial["offset"], len(header))
                with path.open("ab") as file:
                    file.write(first[-2:] + b"[DEBUG] /private/user\n")
                step = jobs.log_read("a", offset=initial["offset"])
                self.assertEqual(step["text"], first.decode())
                self.assertEqual(step["offset"], path.stat().st_size)
                last = "第 1 章完成，新增 3 条待审草稿\n".encode()
                with path.open("ab") as file:
                    file.write(last)
                self.assertEqual(
                    jobs.log_read("a", offset=step["offset"])["text"], last.decode()
                )
                self.assertEqual(jobs.log_tail("a"), (first + last).decode())
                self.assertEqual(jobs.log_tail("a", max_bytes=len(last)), last.decode())

    def test_launch_failure_leaves_private_diagnostic_and_public_job_id(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "_JOB_DIR", Path(directory)),
            patch.object(jobs, "_launch", side_effect=OSError("private path")),
        ):
            reply = jobs.start("test", ["/server/private/script"])
            self.assertFalse(reply["ok"])
            (log,) = Path(directory).glob("*.log")
            self.assertIn(log.stem, reply["error"])
            self.assertNotIn("private", reply["error"])
            self.assertIn("private path", log.read_text(encoding="utf-8"))
