"""后台任务：从面板触发翻译 / 回译等长耗时命令，并实时查看日志。

设计要点
--------
* **同一时刻只允许一个任务**。翻译必须按章节顺序推进（术语库是"先到先得"的，
  并发翻译同一部作品会互相污染术语），所以宁可排队也不要并行。
* 用子进程调用现有 CLI（scripts/translate.py / scripts/check.py …），不复制它们的逻辑。
* 完整命令、stdout 和 stderr 留在 log/panel_jobs/<job_id>.log。
  面板和实时事件使用同一份面向用户的进度信息。
* 取消 = 终止进程组，避免留下孤儿子进程。
"""

from __future__ import annotations

import datetime
import json
import os
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from novelkit import config, observer, text

from . import job_progress, snippets

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = _PROJECT_ROOT / "scripts"
_JOB_DIR = _PROJECT_ROOT / "log" / "panel_jobs"

_LOCK = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_ORDER: List[str] = []
_MAX_JOBS = 40
_LOG_TAIL_BYTES = 24000


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def active_job() -> Optional[Dict[str, Any]]:
    for job_id in reversed(_ORDER):
        job = _JOBS.get(job_id)
        if job and job["state"] == "running":
            return job
    return None


def _launch(argv, handle, *, pipe=False):
    return subprocess.Popen(
        argv,
        cwd=str(_PROJECT_ROOT),
        stdout=handle,
        stderr=subprocess.STDOUT,
        stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
        start_new_session=True,  # 便于整组终止
    )


def start(kind: str, argv: List[str], *, label: str = "",
          work: str = "", chapter: Optional[int] = None,
          after_success: Optional[List[str]] = None,
          expected_versions: Optional[Dict[int, str]] = None,
          private_input: Optional[bytes] = None,
          follow_input: Optional[bytes] = None) -> Dict[str, Any]:
    """启动一个后台任务。若已有任务在跑则拒绝（返回 ok=False）。"""
    with _LOCK:
        running = active_job()
        if running is not None:
            return {
                "ok": False,
                "error": f"已有任务在运行（{running['label']}，开始于 {running['started']}），"
                         "请等它结束或先取消。翻译需要按章节顺序进行，不能并行。",
                "active": public(running),
            }

        job_id = uuid.uuid4().hex[:12]
        log_path = _JOB_DIR / f"{job_id}.log"
        try:
            _JOB_DIR.mkdir(parents=True, exist_ok=True)
            handle = open(log_path, "w", encoding="utf-8", buffering=1)
        except OSError:
            return {"ok": False, "error": "无法创建任务日志，请检查服务器磁盘空间和目录权限"}
        instruction = ""
        manifest = ""
        try:
            if expected_versions:
                # Do not put hundreds of hashes on the command line (or in the job log).
                path = _JOB_DIR / f"{job_id}.versions.json"
                with path.open("x", encoding="utf-8") as output:
                    manifest = str(path)
                    json.dump(expected_versions, output)
                argv = [*argv, "--expected-versions", manifest]
            handle.write(f"[面板] 任务 {kind} 启动于 {_now()}\n")
            instruction = snippets.materialise(work, kind) if work and kind in (
                "translate", "retranslate", "refine") else ""
            if instruction:
                argv = [*argv, "--instruction-file", instruction]
            handle.write(f"[面板] 命令: {' '.join(argv)}\n")
            handle.write(f"[面板] 工作目录: {_PROJECT_ROOT}\n")
            handle.write("-" * 60 + "\n")
            # Skip the entire private header, even if an argument spans lines.
            output_start = handle.tell()
            process = _launch(argv, handle) if private_input is None else _launch(argv, handle, pipe=True)
        except Exception as exc:  # noqa: BLE001
            handle.write(f"[面板] 启动失败: {type(exc).__name__}: {exc}\n")
            handle.close()
            _clear_instruction(instruction)
            _clear_instruction(manifest)
            return {"ok": False, "error": f"任务启动失败，请查看服务器日志（任务 {job_id}）"}

        job = {
            "id": job_id,
            "kind": kind,
            "work": work,
            "chapter": chapter,
            "label": label or kind,
            "state": "running",
            "pid": process.pid,
            "started": _now(),
            "ended": None,
            "returncode": None,
            "log_path": str(log_path),
            "_output_start": output_start,
            "_after_success": after_success,
            "_instruction": instruction,
            "_manifest": manifest,
            "_process": process,
            "_handle": handle,
        }
        _JOBS[job_id] = job
        _ORDER.append(job_id)
        while len(_ORDER) > _MAX_JOBS:
            oldest = _ORDER.pop(0)
            stale = _JOBS.pop(oldest, None)
            if stale and stale["state"] == "running":
                _ORDER.insert(0, oldest)  # 运行中的不淘汰
                _JOBS[oldest] = stale
                break

        threading.Thread(target=_wait, args=(job_id, private_input, follow_input), daemon=True).start()
        return {"ok": True, "job": public(job)}


def _finish(process, private_input):
    if private_input is None:
        return process.wait()
    # Never put the selected profile in argv, a file or the job record.
    process.communicate(input=private_input)
    return process.returncode


def _wait(job_id: str, private_input: Optional[bytes] = None, follow_input: Optional[bytes] = None) -> None:
    job = _JOBS.get(job_id)
    if job is None:
        return
    code = _finish(job["_process"], private_input)
    # Keep the same job, log and cancellation boundary, even between processes.
    # An optional extraction failure must never undo a completed translation.
    incomplete = False
    if code == 0 and job["_after_success"]:
        try:
            with _LOCK:
                if not job.get("_cancel_requested"):
                    handle = job["_handle"]
                    handle.write("\n[面板] 翻译已保存，开始提取剧情记忆草稿\n")
                    # Keep follow-up arguments on one private line, even for multiline values.
                    handle.write("[面板] 命令: " + json.dumps(job["_after_success"]) + "\n")
                    process = _launch(job["_after_success"], handle, pipe=follow_input is not None)
                    job.update(_process=process, pid=process.pid)
                else:
                    process = None
            if process and _finish(process, follow_input):
                incomplete = True
                handle.write("[面板] 记忆提取未完成，译文已保留，可重新估算后继续\n")
        except (OSError, ValueError):
            incomplete = True
            try:
                job["_handle"].write("[面板] 记忆提取启动失败，译文已保留\n")
            except OSError:
                pass
    with _LOCK:
        if incomplete:
            detail = "已取消" if job.get("_cancel_requested") else "未完成"
            job["label"] = f"译文已保存，剧情提取{detail} · {job['work']}"
        job["returncode"] = code
        job["ended"] = _now()
        handle = job.get("_handle")
        if handle:
            try:
                handle.write("\n" + "-" * 60 + f"\n[面板] 任务结束，退出码 {code}，于 {job['ended']}\n")
                handle.close()
            except OSError:
                pass
            job["_handle"] = None
        _clear_instruction(job.get("_instruction"))
        _clear_instruction(job.get("_manifest"))
        # 子进程真正退出且日志已写完，才能释放单任务限制、向 SSE 发布终态。
        if job.get("_cancel_requested"):
            job["state"] = "cancelled"
        else:
            job["state"] = "done" if code == 0 else "failed"


def cancel(job_id: str) -> Dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return {"ok": False, "error": "任务不存在"}
        if job["state"] != "running" or job["_process"].poll() is not None:
            return {"ok": False, "error": "任务已经结束"}
        process = job["_process"]
        try:
            if os.name == "nt":
                process.terminate()
            else:
                os.killpg(process.pid, signal.SIGTERM)
        except OSError as exc:
            return {"ok": False, "error": f"取消任务失败：{exc}"}
        job["_cancel_requested"] = True
        return {"ok": True, "job": public(job)}


def _clear_instruction(path: Optional[str]) -> None:
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def log_tail(job_id: str, *, max_bytes: int = _LOG_TAIL_BYTES) -> str:
    return log_read(job_id, offset=-1, max_bytes=max_bytes)["text"]


def log_read(job_id: str, *, offset: int = 0,
             max_bytes: int = _LOG_TAIL_BYTES) -> Dict[str, Any]:
    """按原文件的字节偏移读取完整行，进度筛选不改变 SSE 的续读位置。"""
    job = _JOBS.get(job_id)
    if job is None:
        return {"text": "", "offset": 0, "size": 0}
    running = job["state"] == "running"
    try:
        with Path(job["log_path"]).open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            floor = min(size, job.get("_output_start", 0))
            tail = offset < 0 or offset > size or size - offset > max_bytes
            start = max(floor, size - max_bytes if tail else offset)
            if tail and start > floor:
                handle.seek(start - 1)
                if not handle.readline(size - start + 1).endswith(b"\n"):
                    # A long line still being written must not leak its suffix.
                    return {"text": "", "offset": -1, "size": size}
                start = handle.tell()
            else:
                handle.seek(start)
            data = handle.read(size - start)
    except OSError:
        return {"text": "", "offset": offset, "size": 0}
    if running:
        # Keep partial lines (including split UTF-8 sequences) private until complete.
        data = data[:data.rfind(b"\n") + 1]
    progress = job_progress.render(data.decode("utf-8", errors="replace"))
    return {"text": progress, "offset": start + len(data), "size": size}


def public(job: Dict[str, Any], *, include_log: bool = True) -> Dict[str, Any]:
    result = {
        "id": job["id"],
        "kind": job["kind"],
        "work": job.get("work"),
        "chapter": job.get("chapter"),
        "label": job["label"],
        "state": job["state"],
        "started": job["started"],
        "ended": job["ended"],
        "returncode": job["returncode"],
    }
    if include_log:
        result["log"] = log_tail(job["id"])
    return result


def get(job_id: str, *, include_log: bool = True) -> Optional[Dict[str, Any]]:
    job = _JOBS.get(job_id)
    return public(job, include_log=include_log) if job else None


def recent() -> list[dict[str, Any]]:
    """Take a consistent snapshot. Older task logs are requested on demand."""
    with _LOCK:
        return [
            public(_JOBS[job_id], include_log=False)
            for job_id in reversed(_ORDER[-10:])
            if job_id in _JOBS
        ]


def latest() -> Optional[Dict[str, Any]]:
    for job_id in reversed(_ORDER):
        job = _JOBS.get(job_id)
        if job:
            return public(job)
    return None


# ---------------------------------------------------------------------------
# 具体任务
# ---------------------------------------------------------------------------

def start_index(work: str):
    argv = [sys.executable, str(_SCRIPTS_DIR / "index_book.py"), "--dir", work]
    return start("index-book", argv, work=work, label=f"本地向量索引 · {work}")


def _retrieval_args(rag, scope, ask, semantic=False):
    if not rag:
        return []
    if scope not in ("all", "past", "future"):
        raise ValueError("检索范围无效")
    result = ["--rag", "--rag-scope", scope] + ([] if ask else ["--no-rag-ask"])
    return result + (["--semantic"] if semantic else [])


def observer_command(task, *, start=None, end=None, force=False, chapters=None):
    argv = [sys.executable, "-u", "-m", "novelkit.observer",
            f"--dir={task.work}", "--version", task.estimate["version"]]
    for key, value in (("start", start), ("end", end), ("chapters", chapters)):
        if value is not None:
            argv.append(f"--{key}={value}")
    if force:
        argv.append("--force")
    return argv


def _translation_input(argv, model, profile, *, feedback=""):
    if profile is not None:
        argv.append("--profile-stdin")
    elif model:
        argv += ["--model", model]
    if feedback:
        argv.append("--feedback-stdin")
        profile = {**(profile or {}), "feedback": feedback}
    return json.dumps(profile, ensure_ascii=False).encode() if profile is not None else None


def start_translate(work: str, chapter: str, *, model: str = "", profile=None, rag: bool = False,
                    rag_scope: str = "all", rag_ask: bool = True, semantic: bool = False, no_memory: bool = False,
                    force: bool = False, rebuild_glossary: bool = False, refine: bool = False,
                    observe: bool = False, feedback: str = "",
                    expected_version: str = "",
                    expected_versions: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    """翻译指定章节。命令与手工运行 scripts/translate.py 完全一致，便于对照排查。"""
    argv = [sys.executable, str(_SCRIPTS_DIR / "translate.py"), "--dir", work, "--chapter", chapter]
    private_input = _translation_input(argv, model, profile, feedback=feedback)
    argv += _retrieval_args(rag, rag_scope, rag_ask, semantic)
    if no_memory:
        argv.append("--no-memory")
    if force:
        argv.append("--force")
    argv.append("--zh")  # 顺手做中文残留检测，面板里能看到结果
    if refine:
        argv.append("--refine")
    if rebuild_glossary:
        argv.append("--rebuild-glossary")
    if expected_version:
        argv += ["--expected-version", expected_version]
    label = f"翻译 {work} 第 {chapter} 章" + ("（RAG）" if rag else "")
    after_success = follow_input = None
    if observe is True:
        # Freeze the confirmed original text, never a subsequent rewrite.
        task = observer.plan(config.workspace_root() / work, chapters=text.parse_chapters(chapter),
                             selection=profile["selection"] if profile is not None else None)
        if task.pending:
            after_success = observer_command(task, chapters=chapter)
            # The observer shares the frozen profile, never the translation note.
            follow_input = _translation_input(after_success, "", profile)
            label += " · 译后提取剧情记忆"
    return start("translate", argv, work=work, after_success=after_success,
                 expected_versions=expected_versions, private_input=private_input, follow_input=follow_input,
                 chapter=int(chapter) if str(chapter).isdecimal() else None, label=label)


def start_retranslate(work: str, chapter: int, rows: List[int], *,
                      model: str = "", profile=None, rag: bool = False,
                      rag_scope: str = "all", rag_ask: bool = True, semantic: bool = False, no_memory: bool = False,
                      allow_term_changes: bool = False, feedback: str = "",
                      expected_version: str = "") -> Dict[str, Any]:
    """局部重译：只重译指定段落（行号来自面板的对齐结果）。"""
    spec = ",".join(str(r) for r in rows)
    argv = [sys.executable, str(_SCRIPTS_DIR / "retranslate.py"),
            "--dir", work, "--chapter", str(chapter), "--rows", spec]
    private_input = _translation_input(argv, model, profile, feedback=feedback)
    argv += _retrieval_args(rag, rag_scope, rag_ask, semantic)
    if no_memory:
        argv.append("--no-memory")
    if allow_term_changes:
        argv.append("--allow-term-changes")
    if expected_version:
        argv += ["--expected-version", expected_version]
    label = f"局部重译 {work} 第 {chapter} 章 · {len(rows)} 段"
    return start("retranslate", argv, work=work, chapter=chapter, private_input=private_input,
                 label=label)


def start_refine(work: str, chapter: int, rows: Optional[List[int]] = None, *,
                 model: str = "", profile=None, rag: bool = False,
                 rag_scope: str = "all", rag_ask: bool = True, semantic: bool = False, no_memory: bool = False,
                 allow_term_changes: bool = False,
                 ignore_draft: bool = False, feedback: str = "",
                 expected_version: str = "") -> Dict[str, Any]:
    """Refine：逐段点评并修订，附改动理由。rows 为空表示全章。"""
    argv = [sys.executable, str(_SCRIPTS_DIR / "refine.py"),
            "--dir", work, "--chapter", str(chapter)]
    if rows:
        argv += ["--rows", ",".join(str(r) for r in rows)]
    private_input = _translation_input(argv, model, profile, feedback=feedback)
    argv += _retrieval_args(rag, rag_scope, rag_ask, semantic)
    if no_memory:
        argv.append("--no-memory")
    if allow_term_changes:
        argv.append("--allow-term-changes")
    if ignore_draft:
        argv.append("--ignore-draft")
    if expected_version:
        argv += ["--expected-version", expected_version]
    scope = f"{len(rows)} 段" if rows else "全章"
    mode = "精修（忽略初稿）" if ignore_draft else "精修"
    return start("refine", argv, work=work, chapter=chapter, private_input=private_input,
                 label=f"{mode} {work} 第 {chapter} 章 · {scope}")


def start_check(work: str, chapter: str = "all", *, back: bool = False,
                review: bool = False) -> Dict[str, Any]:
    argv = [sys.executable, str(_SCRIPTS_DIR / "check.py"), "--dir", work,
            "--chapter", chapter, "--zh"]
    if back:
        argv.append("--back")
    if review:
        argv.append("--review")
    return start("check", argv, work=work, label=f"校对 {work} {chapter}")
