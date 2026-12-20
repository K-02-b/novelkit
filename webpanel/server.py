#!/usr/bin/env python3
"""网文项目 Web 面板（零第三方依赖，纯标准库）。

启动：
    .venv/bin/python webpanel/server.py                  # 默认 127.0.0.1:8897（仅本机）
    .venv/bin/python webpanel/server.py --port 9000      # 换端口
    PANEL_TOKEN=xxx .venv/bin/python webpanel/server.py --host 0.0.0.0   # 云服务器

零第三方依赖：后端只用标准库，系统 python3 就能跑起来。面板负责作品浏览、
中英对照、术语库、文风参考和后台翻译。EPUB 解析与模型调用按需加载可选依赖，
使用完整功能请从安装了 requirements.txt 的虚拟环境启动。

安全模型
--------
* **本机模式（默认）**：只监听 127.0.0.1，并拒绝非本机来源的请求。
* **远程模式**：监听非回环地址时**必须**配置访问令牌（`--token` / `PANEL_TOKEN`），
  否则拒绝启动（fail-closed，避免把面板裸奔到公网）。
  配置令牌后，浏览器在 /login 页面提交令牌换取 HttpOnly Cookie。
  登录页及其静态资源可公开加载，未登录的私有接口返回 401。
* 页面上永远不显示 API Key 或令牌值本身。

生产建议：再用 Nginx/Caddy 套一层 HTTPS 反向代理，见 deploy/cloud.md。
"""

from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, quote_from_bytes, unquote, urlparse, urlsplit

_HERE = Path(__file__).resolve().parent
_PROJECT_ROOT = _HERE.parent
for path in (str(_PROJECT_ROOT), str(_HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

from services import credentials as creds_service  # noqa: E402
from services import import_epub as epub_service  # noqa: E402
from services import jobs as jobs_service  # noqa: E402
from services import editor as editor_service  # noqa: E402
from services import works as works_service  # noqa: E402
from services import continuity, covers, observer, planning as planning_service, style_library  # noqa: E402
from novelkit import memory, planning, prompt, review_trace, semantic, story, styles  # noqa: E402
from services import library  # noqa: E402
from services import tools as tools_service  # noqa: E402
from services import snippets as snippets_service  # noqa: E402
from services import glossary_edit as glossary_edit_service  # noqa: E402
from novelkit import config as nkconfig, storage, text as nktext  # noqa: E402

STATIC_DIR = _HERE / "static"
MAX_BODY = 96 * 1024 * 1024  # EPUB 上传走 base64，放宽上限

# 访问令牌：为空 = 本机模式（只允许回环来源）。由 main() 根据 --token/PANEL_TOKEN 设置。
AUTH_TOKEN = ""
AUTH_COOKIE = "novelkit_token"
# 这些路径在未认证时也要能访问（登录页与登出）。
PUBLIC_PATHS = {"/login", "/logout"}


def token_ok(candidate: str) -> bool:
    """常量时间比较，避免通过响应时间猜令牌。"""
    return bool(AUTH_TOKEN) and hmac.compare_digest((candidate or "").encode(), AUTH_TOKEN.encode())


def is_loopback_host(host: str) -> bool:
    return (host or "").strip() in ("127.0.0.1", "::1", "localhost", "")


# ---------------------------------------------------------------------------
# 外部工具反向代理（/tools/<id>/... → tools.json 里配置的地址）
# ---------------------------------------------------------------------------

# 关闭后 /tools/ 一律 403，侧栏改为直连（--no-tool-proxy / PANEL_TOOL_PROXY=0）
TOOL_PROXY_ENABLED = True
PROXY_TIMEOUT = 300
# 逐跳首部 + 由本进程重新计算的首部，不原样转发
_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "trailers", "transfer-encoding", "upgrade",
    "host", "content-length", "accept-encoding",
}
# 这些类型才做前缀改写（二进制一律原样透传）
_PROXY_TEXT_TYPES = {
    "text/html", "text/css", "text/plain", "text/javascript", "application/javascript",
    "application/json", "application/xml", "text/xml", "image/svg+xml",
}


def _proxy_prefix(tool_id: str) -> str:
    return "/tools/" + tool_id


_PATH_SAFE = "/:@!$&'()*+,;=%"


def _tool_uri(value: str, safe: str = _PATH_SAFE) -> str:
    # 保留已经转义的字节。裸百分号是文件名的一部分。
    return quote(re.sub(r"%(?![\da-fA-F]{2})", "%25", value), safe=safe)


def _wire_uri(value: str) -> str:
    # http.server 和 http.client 按 Latin-1 映射头部字节，避免把裸 UTF-8 编码两次。
    return quote_from_bytes(value.encode("latin-1"), safe=_PATH_SAFE + "?#[]")


def rewrite_tool_body(text: str, prefix: str, segments: List[str]) -> str:
    """把外部工具响应体里的**根绝对路径**改写到面板子路径下。

    这类 WebUI 普遍写死 `/api/...`、`/assets/...`，挂在 `/tools/<id>/` 下会 404。
    只改写注册表里显式声明的前缀（`proxy_prefixes`），避免误伤正文里的其它斜杠路径；
    同时覆盖 JS 的三种引号与 CSS 的 `url(` 写法。
    """
    for seg in segments or []:
        if not seg.startswith("/"):
            continue
        target = prefix + seg
        for lead in ('"', "'", "`", "("):
            text = text.replace(lead + seg, lead + target)
    return text


def rewrite_tool_location(value: str, base: str, prefix: str) -> str:
    """302/301 的 Location：站内相对路径加前缀，指向工具自身源站的绝对地址换成面板路径。"""
    if not value:
        return value
    value = _tool_uri(value, _PATH_SAFE + "?#[]")
    if value.startswith("/"):
        return prefix + value
    root = base.rstrip("/")
    if value == root:
        return prefix + "/"
    if value.startswith(root + "/"):
        return prefix + value[len(root):]
    return value


def rewrite_tool_cookie(value: str, prefix: str) -> str:
    """把下载器下发的 Cookie 限制在 /tools/<id>/ 下（Path=/ → Path=/tools/<id>/）。"""
    if not value:
        return value
    return re.sub(r"(?i)(;\s*Path=)/", lambda m: m.group(1) + prefix + "/", value)


def _normalized_authority(host: str, scheme: str) -> str:
    raw = (host or "").strip()
    if not raw or any(c.isspace() for c in raw) or "/" in raw or "@" in raw:
        return ""
    try:
        parsed = urlparse(f"{scheme}://{raw}")
    except ValueError:
        return ""
    if not parsed.hostname:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    hostname = parsed.hostname.lower()
    if ":" in hostname:
        hostname = f"[{hostname}]"
    default_port = 443 if scheme == "https" else 80
    if port is None or port == default_port:
        return hostname
    return f"{hostname}:{port}"


def tool_origin_allowed(origin: str, host: str, forwarded_host: str = "") -> bool:
    """校验浏览器的 Origin 与当前面板外部 Host / X-Forwarded-Host 同源。"""
    raw = (origin or "").strip()
    if not raw:
        return True
    if raw.lower() == "null":
        return False
    try:
        parsed = urlparse(raw)
    except ValueError:
        return False
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        return False
    origin_auth = _normalized_authority(parsed.netloc, parsed.scheme)
    if not origin_auth:
        return False
    allowed = set()
    for candidate in (host, (forwarded_host or "").split(",")[0]):
        auth = _normalized_authority(candidate, parsed.scheme)
        if auth:
            allowed.add(auth)
    return origin_auth in allowed


def rewrite_tool_referer(referer: str, target_url: str, prefix: str) -> str:
    """把发往上游工具的 Referer 改写为上游工具自身的 origin 与子路径。"""
    pt = urlparse(target_url)
    upstream_origin = f"{pt.scheme}://{pt.netloc}"
    raw = (referer or "").strip()
    if not raw:
        return ""
    try:
        pr = urlsplit(raw)
    except ValueError:
        return upstream_origin + "/"
    if pr.scheme not in ("http", "https") or not pr.hostname:
        return upstream_origin + "/"
    path = pr.path or "/"
    if path == prefix:
        sub = "/"
    elif path.startswith(prefix + "/"):
        sub = path[len(prefix):]
    else:
        sub = "/"
    return upstream_origin + _tool_uri(sub) + ("?" + _tool_uri(pr.query, _PATH_SAFE + "?[]") if pr.query else "")


def proxy_target(tool: Dict[str, Any], subpath: str, query: str) -> Tuple[str, str]:
    """由工具配置 + 子路径拼出上游 URL；返回 (url, 错误)。"""
    base = str(tool.get("url") or "")
    parsed_base = urlparse(base)
    if parsed_base.scheme not in ("http", "https") or not parsed_base.hostname:
        return "", "外部工具地址无效"
    # 只解码副本用于检查，转发时保留 %2F、%23、%3F 等文件名中的转义字符。
    decoded = unquote(subpath)
    if ".." in decoded.replace("\\", "/").split("/") or "\x00" in decoded:
        return "", "外部工具路径非法"
    target = base.rstrip("/") + "/" + _tool_uri(subpath.lstrip("/"))
    if query:
        target += "?" + _tool_uri(query, _PATH_SAFE + "?[]")
    parsed = urlparse(target)
    # 只允许打到配置里那一台主机，防止用 ../ 或 // 把请求引到别处（SSRF）
    if (parsed.scheme, parsed.hostname, parsed.port) != (
            parsed_base.scheme, parsed_base.hostname, parsed_base.port):
        return "", "外部工具路径非法"
    return target, ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """反代必须把 3xx **原样回给浏览器**：让 urllib 自己跟随会把
    下载器的 /login 跳到上游本地（甚至跟丢），浏览器看到的就不是工具的页面了。"""

    def redirect_request(self, *args, **kwargs):  # noqa: D102
        return None


_PROXY_OPENER = urllib.request.build_opener(_NoRedirect)


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------

Route = Tuple[str, re.Pattern, Callable]


def _json_response(handler: "PanelHandler", payload: Any, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _error(handler: "PanelHandler", message: str, status: int = 400) -> None:
    _json_response(handler, {"ok": False, "error": message}, status)


def _work_dir(name: str) -> Optional[Path]:
    """把作品名解析成目录，并确保它确实是工作区（works/）内的作品目录。"""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    ws_root = library.workspace_root()
    candidate = (ws_root / name).resolve()
    try:
        candidate.relative_to(ws_root)
    except ValueError:
        return None
    if not library.is_work_dir(candidate):
        return None
    return candidate


# ---------------------------------------------------------------------------
# API 实现
# ---------------------------------------------------------------------------

def api_health(handler, match, body, query) -> None:
    _json_response(handler, {
        "ok": True,
        "service": "novel-webpanel",
        "python": sys.executable,
        "project_root": str(_PROJECT_ROOT),
        "workspace_root": str(library.workspace_root()),
        "auth_required": bool(AUTH_TOKEN),
        "tool_proxy": bool(TOOL_PROXY_ENABLED),
        "sample_available": works_service.has_sample(),
        "job": jobs_service.latest(),
    })


def api_works(handler, match, body, query) -> None:
    _json_response(handler, {"ok": True, "works": library.list_works()})


def api_chapters(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    _json_response(handler, {
        "ok": True,
        "work": work.name,
        "prompt": library.work_prompt(work),
        "chapters": library.chapter_inventory(work),
    })


def api_chapter(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        number = int(match.group("num"))
    except ValueError:
        return _error(handler, "章节号无效")
    revision = storage.version(work, number)
    data = library.read_chapter(work, number)
    data["insights"] = continuity.insights(work, number, data, revision)
    data["version"] = storage.check_version(work, number, revision)
    data["ok"] = True
    data["work"] = work.name
    _json_response(handler, data)


def api_cover(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    if handler.command == "GET":
        return _json_response(handler, covers.view(work, query))
    result = covers.update(work, body)
    _json_response(handler, result, 200 if result.get("ok") else 409)


def api_cover_asset(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    token = match.group("asset")
    download = query.get("download") == ["1"]
    try:
        raw, mime, ext = covers.asset(work, token, not download and query.get("thumb") == ["1"])
    except covers.Error:
        return _error(handler, "未找到封面图片", 404)
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
    handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
    if download:
        handler.send_header("Content-Disposition", f'attachment; filename="cover-{token}.{ext}"')
    handler.end_headers()
    handler.wfile.write(raw)


def api_story(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    section = match.group("section")
    if section == "review-trace":
        result = review_trace.page(work, query.get("batch", [""])[0], query.get("before", [""])[0])
        return _json_response(handler, {"ok": True, **result})
    if section == "planning":
        result = planning.book(work) if handler.command == "GET" else planning_service.request(work, body)
        return _json_response(handler, result, 200 if result.get("ok") else 409)
    if section in ("observer", "review"):
        request = observer.request if section == "observer" else observer.review_request
        result = request(work, body)
        return _json_response(handler, result, 200 if result.get("ok") else 409)
    result = story.book(work) if handler.command == "GET" else story.update(work, body)
    _json_response(handler, {"ok": True, **result})


def api_continuity(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    groups = match.groupdict()
    number = int(groups["num"]) if groups.get("num") is not None else None
    if groups.get("token"):
        change = body if handler.command == "POST" else None
        result = continuity.candidate(work, number, groups["token"], change)
    elif groups.get("action") == "preview":
        result = continuity.preview(work, number, body)
    elif groups.get("action") == "suggest":
        result = continuity.suggest(work, number, body)
    elif groups.get("action") == "status":
        result = {"semantic": semantic.status(work)}
    elif groups.get("scan"):
        result = continuity.scan(work, query.get("after", ["-1"])[0])
    elif handler.command == "POST":
        result = {"version": memory.update(work, body)["version"]}
    else:
        result = continuity.book(work, number)
    _json_response(handler, {"ok": True, **result})


def api_glossary(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    tracker = library.active_tracker(work)
    global_glossary = library.read_global_glossary()
    # 把全局术语并进总表一起展示：chapter = -1 表示"全局"，跨作品共用。
    # 这里和翻译使用相同的优先级：作品 > 全局 > 章节。
    per_chapter: Dict[str, Any] = {}
    for number in library.chapter_inventory(work):
        gloss = library.read_glossary(work, number["num"])
        if gloss:
            per_chapter[str(number["num"])] = gloss
    _json_response(handler, {"ok": True, "work": work.name, "tracker": tracker,
                             "global_count": sum(len(global_glossary.get(c) or {})
                                                  for c in library.glossary_categories()),
                             "chapters": per_chapter,
                             "conflicts": library.read_conflicts(work)})


def api_conflicts(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    records = library.read_conflicts(work)
    _json_response(handler, {
        "ok": True,
        "work": work.name,
        "conflicts": records,
        "blocked": len([r for r in records if r.get("action") == "ignored"]),
        "overridden": len([r for r in records if r.get("action") == "overridden"]),
    })


def api_search(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    text = (query.get("q") or [""])[0]
    _json_response(handler, {"ok": True, "work": work.name,
                             "hits": library.search_chapters(work, text)})


class RequestError(ValueError):
    """A validation error safe to show directly to the panel user."""


@storage.locked()
def api_index_book(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    if not semantic.status(work)["ready"]:
        return _error(handler, "请先配置本地向量模型和依赖")
    result = jobs_service.start_index(work.name)
    _json_response(handler, result, 200 if result.get("ok") else 409)


def _translation_model(body):
    # Older callers override only the model ID on the active service.
    if "profile_id" not in body and "profile_version" not in body:
        return {"model": str(body.get("model") or "")}
    use_default = "profile_id" not in body and "model" not in body
    try:
        return {"profile": creds_service.text_profile(body, "翻译", use_default=use_default)}
    except ValueError as exc:
        raise RequestError(str(exc)) from exc


def _retrieval(body):
    scope = body.get("rag_scope", "all")
    if scope not in ("past", "future", "all"):
        raise RequestError("检索范围应为 past、future 或 all")
    return {"rag": body.get("rag") is True, "rag_scope": scope, "rag_ask": body.get("rag_ask", True) is True,
            "semantic": body.get("semantic") is True, "no_memory": body.get("no_memory") is True}


def _has_translation(work, number):
    try:
        return nktext.has_translation(work / f"{number}_translated.txt")
    except (OSError, UnicodeError) as exc:
        raise RequestError(f"无法读取第 {number} 章译文，请检查文件权限和 UTF-8 编码") from exc


def _draft_version(work, chapter, body):
    revision = storage.check_version(work, chapter, body.get("version"))
    if not _has_translation(work, chapter):
        raise RequestError(f"第 {chapter} 章暂无译文，请先翻译整章")
    return revision


@storage.locked()
def api_translate(handler, match, body, query) -> None:
    """从面板触发翻译（后台任务）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    chapter = str(body.get("chapter", "")).strip()
    try:
        numbers = nktext.parse_chapters(chapter)
    except ValueError as exc:
        return _error(handler, str(exc))
    if not numbers:
        return _error(handler, "请选择一个有效章节")
    force = body.get("force") is True
    if len(numbers) > 1 and body.get("version") is not None:
        return _error(handler, "单章版本不能用于多个章节")
    versions = {}
    for number in numbers:
        if not (work / f"{number}_origin.txt").is_file():
            return _error(handler, f"请先添加第 {number} 章原文")
        versions[number] = storage.check_version(work, number, body.get("version"))
        if not force and _has_translation(work, number):
            return _error(handler, f"第 {number} 章已有译文，请确认覆盖", 409)
    result = jobs_service.start_translate(
        work.name, str(numbers[0]) if len(numbers) == 1 else chapter,
        expected_version=versions[numbers[0]] if len(numbers) == 1 else "",
        expected_versions=versions if len(numbers) > 1 else None,
        **_translation_model(body),
        **_retrieval(body),
        force=force,
        rebuild_glossary=body.get("rebuild_glossary") is True,
        refine=body.get("auto_refine") is True,
        observe=body.get("observe") is True,
    )
    _json_response(handler, result, 200 if result.get("ok") else 409)


def _number(value) -> int:
    """Accept a chapter number or a string of digits, never round a float."""
    if not str(value).isdecimal():
        raise ValueError("无效的编号")
    return int(value)


def _selection(body):
    rows = body.get("rows", [])
    if not isinstance(rows, list):
        raise ValueError("段落编号必须是数组")
    selected = sorted({_number(row) for row in rows})
    if selected and selected[0] < 1:
        raise ValueError("段落编号从 1 开始")
    return _number(body.get("chapter")), selected


@storage.locked()
def api_retranslate(handler, match, body, query) -> None:
    """局部重译指定段落。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        chapter, rows = _selection(body)
    except ValueError as exc:
        return _error(handler, f"章节或段落编号无效：{exc}")
    if not rows:
        return _error(handler, "没有选中任何段落")
    result = jobs_service.start_retranslate(
        work.name, chapter, rows,
        **_translation_model(body),
        expected_version=_draft_version(work, chapter, body),
        **_retrieval(body),
        allow_term_changes=body.get("allow_term_changes") is True,
    )
    _json_response(handler, result, 200 if result.get("ok") else 409)


def api_snippets(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    _json_response(handler, snippets_service.get_all(work.name))


@storage.locked()
def api_snippets_save(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    result = snippets_service.save(work.name, str(body.get("kind") or ""),
                                   str(body.get("text") or ""))
    _json_response(handler, result, 200 if result.get("ok") else 400)


@storage.locked()
def api_refine(handler, match, body, query) -> None:
    """Refine：逐段点评并修订（rows 为空 = 全章）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        chapter, rows = _selection(body)
    except ValueError as exc:
        return _error(handler, f"章节或段落编号无效：{exc}")
    try:
        feedback = prompt.refine_feedback(body.get("feedback", ""))
    except ValueError as exc:
        raise RequestError(str(exc)) from exc
    result = jobs_service.start_refine(
        work.name, chapter, rows or None,
        feedback=feedback,
        **_translation_model(body),
        expected_version=_draft_version(work, chapter, body),
        **_retrieval(body),
        allow_term_changes=body.get("allow_term_changes") is True,
        ignore_draft=bool(body.get("ignore_draft")),
    )
    _json_response(handler, result, 200 if result.get("ok") else 409)


def api_global_glossary(handler, match, body, query) -> None:
    """全局术语库：所有作品共用的那一层（独立视图，不属于任何作品）。"""
    _json_response(handler, glossary_edit_service.read_global(
        str(nkconfig.GLOBAL_GLOSSARY_PATH)))


@storage.locked()
def api_global_glossary_term(handler, match, body, query) -> None:
    """往全局术语库里新增/修改一条（同样遵守先到先得，需 force 才覆盖）。"""
    try:
        chapter = body.get("chapter")
        chapter_num = _number(chapter) if chapter not in (None, "") else None
    except (TypeError, ValueError):
        return _error(handler, "章节号无效")
    result = glossary_edit_service.add_term(
        library.workspace_root(), str(nkconfig.GLOBAL_GLOSSARY_PATH),
        term=str(body.get("term") or ""),
        translation=str(body.get("translation") or ""),
        category=str(body.get("category") or "fixed_terms"),
        context=str(body.get("context") or ""),
        chapter=chapter_num, expected_value=body.get("expected_value"),
        force=body.get("force") is True,
        scope="global", update_tracker=False,
    )
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_global_glossary_lookup(handler, match, body, query) -> None:
    """在全局术语库里查一条（提交前提示会不会撞已有译法）。"""
    term = (query.get("term") or [""])[0]
    _json_response(handler, glossary_edit_service.search(
        _PROJECT_ROOT, str(nkconfig.GLOBAL_GLOSSARY_PATH), term))


@storage.locked()
def api_glossary_term(handler, match, body, query) -> None:
    """手工新增/修正一条术语（尊重先到先得，全局 glossary.json 不可覆盖）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    chapter = body.get("chapter")
    try:
        chapter_num = _number(chapter) if chapter not in (None, "") else None
    except (TypeError, ValueError):
        return _error(handler, "章节号无效")
    result = glossary_edit_service.add_term(
        work, str(nkconfig.GLOBAL_GLOSSARY_PATH),
        term=str(body.get("term") or ""),
        translation=str(body.get("translation") or ""),
        category=str(body.get("category") or "fixed_terms"),
        context=str(body.get("context") or ""),
        chapter=chapter_num, expected_value=body.get("expected_value"),
        force=body.get("force") is True,
        scope=str(body.get("scope") or "chapter"),
    )
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_glossary_term_lookup(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    term = (query.get("term") or [""])[0]
    _json_response(handler, glossary_edit_service.search(
        work, str(nkconfig.GLOBAL_GLOSSARY_PATH), term))


@storage.locked()
def api_glossary_term_delete(handler, match, body, query) -> None:
    global_only = "work" not in match.groupdict()
    work = library.workspace_root() if global_only else _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    result = glossary_edit_service.delete_term(
        work, str(nkconfig.GLOBAL_GLOSSARY_PATH),
        term=str(body.get("term") or ""), context=str(body.get("context") or ""),
        category=str(body.get("category") or ""),
        scope="global" if global_only else str(body.get("scope") or "chapter"),
        chapter=body.get("chapter"), expected_value=body.get("expected_value"),
    )
    _json_response(handler, result, 200 if result.get("ok") else 400)


@storage.locked()
def api_chapter_delete(handler, match, body, query) -> None:
    """删除一章（正文各文件 + 本章术语，先备份到 .backups/）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        number = int(match.group("num"))
    except ValueError:
        return _error(handler, "章节号无效")
    try:
        result = editor_service.delete_chapter(
            work, number, expected=body.get("version"),
            include_glossary=bool(body.get("include_glossary", True)))
    except editor_service.EditorError as exc:
        return _error(handler, str(exc), 400)
    _json_response(handler, result)


@storage.locked()
def api_work_rename(handler, match, body, query) -> None:
    """给作品目录改名（作品名就是目录名）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    active = jobs_service.active_job()
    if active and active.get("work") == work.name:
        return _error(handler, "请等这部作品的任务结束后再管理作品目录", 409)
    try:
        result = works_service.rename(work, str(body.get("name") or ""),
                                      root=library.workspace_root())
    except works_service.WorkError as exc:
        return _error(handler, str(exc), 400)
    _json_response(handler, result)


@storage.locked()
def api_work_delete(handler, match, body, query) -> None:
    """把整部作品移入工作区根的 .trash/（不是真删，随时可恢复）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    active = jobs_service.active_job()
    if active and active.get("work") == work.name:
        return _error(handler, "请等这部作品的任务结束后再管理作品目录", 409)
    try:
        result = works_service.delete(work, root=library.workspace_root())
    except works_service.WorkError as exc:
        return _error(handler, str(exc), 400)
    _json_response(handler, result)


def api_tools(handler, match, body, query) -> None:
    _json_response(handler, {"ok": True, "tools": tools_service.list_tools()})


@storage.locked()
def api_tool_update(handler, match, body, query) -> None:
    result = tools_service.set_url(str(body.get("id") or ""), str(body.get("url") or ""))
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_jobs(handler, match, body, query) -> None:
    if query.get("recent") == ["1"]:
        recent = jobs_service.recent()
        latest = {**recent[0], "log": jobs_service.log_tail(recent[0]["id"])} if recent else None
        return _json_response(handler, {"ok": True, "latest": latest, "recent": recent})
    _json_response(handler, {"ok": True, "latest": jobs_service.latest()})


def api_job_detail(handler, match, body, query) -> None:
    job = jobs_service.get(match.group("job"))
    if job is None:
        return _error(handler, "任务不存在", 404)
    _json_response(handler, {"ok": True, "job": job})


def api_job_cancel(handler, match, body, query) -> None:
    result = jobs_service.cancel(match.group("job"))
    _json_response(handler, result, 200 if result.get("ok") else 400)


# SSE：任务日志实时推送，替代前端每 1.5s 轮询 /api/jobs/<id>。
SSE_POLL_SECONDS = 0.25        # 检查日志是否有新增的间隔
SSE_KEEPALIVE_SECONDS = 15.0   # 空闲时发注释行，避免中间层掐掉长连接


def _sse_frame(event: str, payload: Any) -> bytes:
    """SSE 帧。用 JSON 承载内容，换行/引号都由 JSON 转义，不用担心多行 data。"""
    data = json.dumps(payload, ensure_ascii=False)
    return f"event: {event}\ndata: {data}\n\n".encode("utf-8")


def _sse_write(handler, frame: bytes) -> bool:
    """写一帧；客户端已断开时安静地返回 False，不往日志里抛栈。"""
    try:
        handler.wfile.write(frame)
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError, OSError):
        return False


def api_job_stream(handler, match, body, query) -> None:
    """`GET /api/jobs/<id>/stream`：任务日志的 SSE 流。

    事件：
      init    {log, job}   建连：先给一段日志尾部与当前任务状态
      append  {chunk}      新增输出（可能连续多次）
      end     {job}        任务已进入终态且输出读完；前端应关闭连接
    """
    job_id = match.group("job")
    job = jobs_service.get(job_id, include_log=False)
    if job is None:
        return _error(handler, "任务不存在", 404)

    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache, no-transform")
    handler.send_header("X-Accel-Buffering", "no")   # 让 Nginx 不要缓冲
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.close_connection = True   # 流结束后不复用这条连接

    first = jobs_service.log_read(job_id, offset=-1)
    if not _sse_write(handler, _sse_frame("init", {"log": first["text"], "job": job})):
        return
    offset = first["offset"]
    last_ping = time.monotonic()

    while True:
        part = jobs_service.log_read(job_id, offset=offset)
        offset = part["offset"]
        if part["text"]:
            if not _sse_write(handler, _sse_frame("append", {"chunk": part["text"]})):
                return
            last_ping = time.monotonic()
            continue

        current = jobs_service.get(job_id, include_log=False)
        if current is None:
            _sse_write(handler, _sse_frame("end", {"job": None}))
            return
        if current["state"] != "running":
            # 进程退出到日志落盘之间有个极小窗口，收尾时再读一次，别漏掉最后几行
            final = jobs_service.log_read(job_id, offset=offset)
            if final["text"]:
                _sse_write(handler, _sse_frame("append", {"chunk": final["text"]}))
            _sse_write(handler, _sse_frame("end", {"job": current}))
            return

        if time.monotonic() - last_ping >= SSE_KEEPALIVE_SECONDS:
            if not _sse_write(handler, b": ping\n\n"):
                return
            last_ping = time.monotonic()
        time.sleep(SSE_POLL_SECONDS)


def api_credentials(handler, match, body, query) -> None:
    status = creds_service.status()
    # 版本只用于比较。配置未变时不重复向每台设备发送完整的模型列表。
    if status.get("ok") and query.get("version") == [status["version"]]:
        return _json_response(handler, {"ok": True, "unchanged": True})
    _json_response(handler, status)


@storage.locked()
def api_credentials_save(handler, match, body, query) -> None:
    if jobs_service.active_job() and ("action" in body or not body.get("dry_run")):
        raise storage.Conflict("有任务正在运行，请等任务结束后再修改模型配置")
    result = creds_service.save(body)
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_credentials_verify(handler, match, body, query) -> None:
    """用当前 API Key 与地址向模型服务发一次最小请求，验证配置可用。"""
    result = creds_service.verify_model_api(body.get("version"))
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_credentials_models(handler, match, body, query) -> None:
    """按表单当前协议、地址与密钥拉取可用模型列表。"""
    result = creds_service.discover_models(body or {})
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_credentials_refresh(handler, match, body, query) -> None:
    """读取指定已保存配置组的最新模型列表，服务调用期间不占用工作区写锁。"""
    result = creds_service.refresh_models(body)
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_styles(handler, match, body, query) -> None:
    root = library.workspace_root()
    if handler.command == "GET":
        rows = [{k: v for k, v in row.items() if k not in ("chapters", "source")} |
                {"count": len(row["chapters"])} for row in styles.catalog(root)]
        return _json_response(handler, {"ok": True, "books": rows})
    source = None
    if "work" in body:
        if not isinstance(body["work"], str) or (source := _work_dir(body["work"])) is None:
            return _error(handler, "译文来源不存在", 404)
    data = style_library.create(body, source)
    _json_response(handler, {"ok": True, "book": data})


def api_style_scan(handler, match, body, query) -> None:
    _json_response(handler, {"ok": True, **style_library.scan(body)})


def api_style_book(handler, match, body, query) -> None:
    key, root = match.group("book"), library.workspace_root()
    if handler.command == "DELETE":
        styles.discard(root, key, body.get("version"))
        return _json_response(handler, {"ok": True})
    data = styles.book(root, key) if handler.command == "GET" else styles.edit(root, key, body)
    _json_response(handler, {"ok": True, "book": data})


def api_style_chapter(handler, match, body, query) -> None:
    raw = styles.chapter_text(library.workspace_root(), match.group("book"), int(match.group("num")))
    _json_response(handler, {"ok": True, "text": raw[:2000], "truncated": len(raw) > 2000})


def api_style_suggest(handler, match, body, query) -> None:
    _json_response(handler, {"ok": True, **style_library.suggest(match.group("book"), body)})


def api_work_style(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    if handler.command == "GET":
        policy = styles.settings(work)
    else:
        policy = styles.configure(work, body)
    _json_response(handler, {"ok": True, "settings": policy})


def api_style_preview(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    number = body.get("chapter")
    if type(number) is not int or number < 0:
        return _error(handler, "请选择有效章节")
    origin = work / f"{number}_origin.txt"
    if not origin.is_file():
        return _error(handler, "章节原文不存在", 404)
    content = origin.read_text(encoding="utf-8")
    chosen = styles.select(work, number, content, body.get("settings"))
    _json_response(handler, {"ok": True, "matches": chosen.matches, "scene": chosen.scene, "tones": chosen.tones,
                             "warnings": chosen.warnings, "block": chosen.block})


@storage.locked()
def api_sample(handler, match, body, query) -> None:
    try:
        result = works_service.import_sample(library.workspace_root())
    except FileExistsError:
        return _error(handler, "工作区已有同名目录，示例未导入。请刷新作品概览。", 409)
    except works_service.WorkError as exc:
        return _error(handler, str(exc))
    _json_response(handler, result)


def api_epub_scan(handler, match, body, query) -> None:
    payload = str(body.get("data") or "")
    if not payload:
        return _error(handler, "缺少上传内容")
    try:
        data = epub_service.decode_base64(payload)
        result = epub_service.scan_bytes(data, str(body.get("filename") or "upload.epub"))
    except epub_service.EpubError as exc:
        return _error(handler, str(exc))
    _json_response(handler, result)


@storage.locked()
def api_epub_commit(handler, match, body, query) -> None:
    try:
        result = epub_service.commit(
            str(body.get("scan_id") or ""),
            str(body.get("work") or ""),
            include_intro=bool(body.get("include_intro", body.get("intro_index") is not None)),
            intro_index=(int(body["intro_index"]) if body.get("intro_index") not in (None, "")
                         else None),
            body_indices=[int(x) for x in (body.get("body_indices") or [])],
            start_number=int(body.get("start_number", 1)),
            overwrite=body.get("overwrite") is True,
        )
    except epub_service.EpubError as exc:
        return _error(handler, str(exc))
    except (TypeError, ValueError) as exc:
        return _error(handler, f"参数错误: {exc}")
    if result.get("ok"):
        epub_service.discard(body["scan_id"])
    _json_response(handler, result, 200 if result.get("ok") else 400)


def api_epub_discard(handler, match, body, query) -> None:
    epub_service.discard(match.group("scan"))
    _json_response(handler, {"ok": True})


def api_chapter_inventory(handler, match, body, query) -> None:
    """章号清单：最大章号、缺译文/缺原文的章节，供编辑器定位。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    _json_response(handler, editor_service.inventory(work))


@storage.locked()
def api_chapter_text(handler, match, body, query) -> None:
    """读取一章原文或译文的纯文本，供本地编辑器加载。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        number = int(match.group("num"))
    except ValueError:
        return _error(handler, "章节号无效")
    side = (query.get("side") or ["translated"])[0]
    if side not in ("origin", "translated"):
        return _error(handler, "side 只能是 origin 或 translated")
    try:
        text = editor_service.read_text(work, number, side)
    except editor_service.EditorError as exc:
        return _error(handler, str(exc))
    _json_response(handler, {"ok": True, "work": work.name, "num": number,
                             "version": storage.version(work, number),
                             "side": side, "text": text, "path":
                             f"{number}_{side}.txt"})


def api_translation_row(handler, match, body, query) -> None:
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        result = editor_service.save_translation_row(
            work, int(match.group("num")), body.get("row"), body.get("text"), body.get("version")
        )
    except editor_service.EditorError as exc:
        return _error(handler, str(exc), 400)
    _json_response(handler, result)


@storage.locked()
def api_chapter_save(handler, match, body, query) -> None:
    """保存一章原文或译文（写前自动备份到 .backups/）。"""
    work = _work_dir(match.group("work"))
    if work is None:
        return _error(handler, "作品不存在", 404)
    try:
        number = int(match.group("num"))
    except ValueError:
        return _error(handler, "章节号无效")
    side = str(body.get("side") or "translated")
    if side not in ("origin", "translated"):
        return _error(handler, "side 只能是 origin 或 translated")
    try:
        result = editor_service.save_text(work, number, side, body.get("text"),
                                          create=bool(body.get("create")), manual=True,
                                          expected=body.get("version"))
    except editor_service.EditorConflict as exc:
        return _error(handler, str(exc), 409)
    except editor_service.EditorError as exc:
        return _error(handler, str(exc), 400)
    _json_response(handler, result)


_REVIEW = re.compile(r"^/api/works/(?P<work>[^/]+)/review/(?P<num>\d{1,9})/(?P<token>[a-f0-9]{12})$")
_COVER = re.compile(r"^/api/works/(?P<work>[^/]+)/cover$")
_COVER_ASSET = re.compile(r"^/api/works/(?P<work>[^/]+)/cover/assets/(?P<asset>[0-9a-f]{32})$")
ROUTES: List[Route] = [
    ("GET", _COVER, api_cover),
    ("POST", _COVER, api_cover),
    ("GET", _COVER_ASSET, api_cover_asset),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/(?P<section>story|planning|review-trace)$"), api_story),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/(?P<section>story|observer|review|planning)$"), api_story),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/memory/(?P<action>status)$"), api_continuity),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/memory(?:/(?P<num>\d{1,9}))?$"), api_continuity),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/memory$"), api_continuity),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/memory/(?P<num>\d{1,9})/(?P<action>preview|suggest)$"), api_continuity),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/review/(?P<scan>scan)$"), api_continuity),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/index-book$"), api_index_book),
    ("GET", _REVIEW, api_continuity),
    ("POST", _REVIEW, api_continuity),
    ("GET", re.compile(r"^/api/health$"), api_health),
    ("GET", re.compile(r"^/api/works$"), api_works),
    ("GET", re.compile(r"^/api/styles$"), api_styles),
    ("POST", re.compile(r"^/api/styles$"), api_styles),
    ("POST", re.compile(r"^/api/styles/scan$"), api_style_scan),
    ("GET", re.compile(r"^/api/styles/(?P<book>[a-f0-9]{32})$"), api_style_book),
    ("POST", re.compile(r"^/api/styles/(?P<book>[a-f0-9]{32})$"), api_style_book),
    ("DELETE", re.compile(r"^/api/styles/(?P<book>[a-f0-9]{32})$"), api_style_book),
    ("GET", re.compile(r"^/api/styles/(?P<book>[a-f0-9]{32})/chapters/(?P<num>\d+)$"), api_style_chapter),
    ("POST", re.compile(r"^/api/styles/(?P<book>[a-f0-9]{32})/summarize$"), api_style_suggest),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/style$"), api_work_style),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/style$"), api_work_style),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/style/preview$"), api_style_preview),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/rename$"), api_work_rename),
    ("DELETE", re.compile(r"^/api/works/(?P<work>[^/]+)$"), api_work_delete),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/chapters$"), api_chapters),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/chapter/(?P<num>\d+)$"), api_chapter),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/glossary$"), api_glossary),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/conflicts$"), api_conflicts),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/search$"), api_search),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/inventory$"), api_chapter_inventory),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/text/(?P<num>\d+)$"), api_chapter_text),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/text/(?P<num>\d+)$"), api_chapter_save),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/chapter/(?P<num>\d+)/row$"), api_translation_row),
    ("DELETE", re.compile(r"^/api/works/(?P<work>[^/]+)/chapter/(?P<num>\d+)$"), api_chapter_delete),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/translate$"), api_translate),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/retranslate$"), api_retranslate),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/refine$"), api_refine),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/snippets$"), api_snippets),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/snippets$"), api_snippets_save),
    ("GET", re.compile(r"^/api/works/(?P<work>[^/]+)/glossary/lookup$"), api_glossary_term_lookup),
    ("POST", re.compile(r"^/api/works/(?P<work>[^/]+)/glossary/term$"), api_glossary_term),
    ("DELETE", re.compile(r"^/api/works/(?P<work>[^/]+)/glossary/term$"), api_glossary_term_delete),
    ("GET", re.compile(r"^/api/glossary/global$"), api_global_glossary),
    ("DELETE", re.compile(r"^/api/glossary/global/term$"), api_glossary_term_delete),
    ("POST", re.compile(r"^/api/glossary/global/term$"), api_global_glossary_term),
    ("GET", re.compile(r"^/api/glossary/global/lookup$"), api_global_glossary_lookup),
    ("GET", re.compile(r"^/api/tools$"), api_tools),
    ("POST", re.compile(r"^/api/tools$"), api_tool_update),
    ("GET", re.compile(r"^/api/jobs$"), api_jobs),
    ("GET", re.compile(r"^/api/jobs/(?P<job>[0-9a-f]+)$"), api_job_detail),
    ("GET", re.compile(r"^/api/jobs/(?P<job>[0-9a-f]+)/stream$"), api_job_stream),
    ("POST", re.compile(r"^/api/jobs/(?P<job>[0-9a-f]+)/cancel$"), api_job_cancel),
    ("GET", re.compile(r"^/api/settings/credentials$"), api_credentials),
    ("POST", re.compile(r"^/api/settings/credentials$"), api_credentials_save),
    ("POST", re.compile(r"^/api/settings/credentials/verify$"), api_credentials_verify),
    ("POST", re.compile(r"^/api/settings/credentials/models$"), api_credentials_models),
    ("POST", re.compile(r"^/api/settings/credentials/refresh$"), api_credentials_refresh),
    ("DELETE", re.compile(r"^/api/import/epub/(?P<scan>[a-f0-9]+)$"), api_epub_discard),
    ("POST", re.compile(r"^/api/import/sample$"), api_sample),
    ("POST", re.compile(r"^/api/import/epub/scan$"), api_epub_scan),
    ("POST", re.compile(r"^/api/import/epub/commit$"), api_epub_commit),
]


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class PanelHandler(BaseHTTPRequestHandler):
    server_version = "NovelPanel/1.0"
    protocol_version = "HTTP/1.1"

    # -- 基础 ---------------------------------------------------------------

    def parse_request(self) -> bool:
        # 在标准库按 Unicode 空白拆分请求行前保护裸 UTF-8（如「全」含 0x85）。
        if not self.raw_requestline.isascii() and b" /tools/" in self.raw_requestline:
            self.raw_requestline = re.sub(
                rb"[\x80-\xff]+", lambda m: quote_from_bytes(m[0]).encode("ascii"), self.raw_requestline
            )
        return super().parse_request()

    def log_message(self, fmt: str, *args: Any) -> None:  # 静音默认 access log
        if os.environ.get("PANEL_VERBOSE"):
            super().log_message(fmt, *args)

    def _client_is_local(self) -> bool:
        host = self.client_address[0] if self.client_address else ""
        return host in ("127.0.0.1", "::1", "localhost")

    # -- 认证 ---------------------------------------------------------------

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie") or ""
        try:
            jar = SimpleCookie()
            jar.load(raw)
        except Exception:  # noqa: BLE001 — 畸形 Cookie 视为未登录
            return ""
        morsel = jar.get(AUTH_COOKIE)
        return morsel.value if morsel else ""

    def _authenticated(self) -> bool:
        return token_ok(self._cookie_token())

    def _set_cookie(self, value: str, *, clear: bool = False) -> None:
        cookie = f"{AUTH_COOKIE}={value}; Path=/; HttpOnly; SameSite=Lax"
        # 走 HTTPS 反向代理时（X-Forwarded-Proto: https）补上 Secure
        if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
            cookie += "; Secure"
        if clear:
            cookie = f"{AUTH_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        self.send_header("Set-Cookie", cookie)

    def _redirect(self, location: str, *, clear_cookie: bool = False,
                  token: Optional[str] = None) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if token is not None:
            self._set_cookie(token)
        elif clear_cookie:
            self._set_cookie("", clear=True)
        self.end_headers()

    def _unauthorized(self, path: str, method: str, next_url: str) -> None:
        if path.startswith("/api/"):
            return _json_response(self, {
                "ok": False, "error": "未认证：请先登录", "auth_required": True,
            }, 401)
        target = "/login" + (f"?next={quote(next_url)}" if next_url else "")
        return self._redirect(target)

    # -- 登录页 -------------------------------------------------------------

    def _handle_auth(self, path: str, method: str, query: Dict[str, List[str]]) -> bool:
        """返回 True 表示请求已被认证流程处理（调用方应立即返回）。

        认证关闭（本机模式）时永远返回 False，由调用方走原来的本机判断。
        """
        if not AUTH_TOKEN:
            if path in PUBLIC_PATHS:      # 没开认证时 /login、/logout 直接回首页
                self._redirect("/")
                return True
            return False

        # The Vue login and workbench share the same public build artifacts.
        # Only serve hashed bundles and icons here. The data APIs stay private.
        if method == "GET" and re.fullmatch(
                r"/static/(?:assets/index-[\w-]+\.(?:js|css)|icon\.(?:ico|png))", path):
            return False

        login_form = path == "/login" and method == "POST"
        if login_form:
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 8192:
                    raise ValueError
                query = parse_qs(self.rfile.read(length).decode("utf-8"))
                self._body_pending = False
            except ValueError:
                self.close_connection = True
                _error(self, "登录表单无效")
                return True
        supplied = (query.get("token") or [""])[0]
        next_url = (query.get("next") or [""])[0]
        if not re.fullmatch(r"/(?![/\\])[^\x00-\x1f\x7f\\]*", next_url):
            next_url = ""
        next_url = quote(next_url, safe="/#?%&=+-._~")

        # Keep compatibility with existing links. The login form uses POST.
        if supplied or login_form:
            if token_ok(supplied):
                self._redirect(next_url or "/", token=supplied)
            elif path == "/login":
                self._redirect("/login?failed=1" + (f"&next={quote(next_url)}" if next_url else ""))
            else:
                self._unauthorized(path, method, next_url)
            return True

        if path == "/logout":
            self._redirect("/login", clear_cookie=True)
            return True

        if self._authenticated():
            if path == "/login":
                self._redirect(next_url or "/")
                return True
            return False

        if path == "/login":
            self._serve_file(STATIC_DIR / "index.html")
        else:
            self._unauthorized(path, method, next_url)
        return True

    def _read_body(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise ValueError("无效的请求体长度") from exc
        if length < 0:
            raise ValueError("无效的请求体长度")
        if length == 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("请求体不完整")
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise ValueError("请求体必须是有效 JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _read_raw_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return b""
        if length <= 0:
            return b""
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        self._body_pending = len(raw) != length
        return raw

    # -- 外部工具反代 -------------------------------------------------------

    def _proxy_tool(self, method: str) -> None:
        if not TOOL_PROXY_ENABLED:
            return _error(self, "面板的外部工具反代已关闭（--no-tool-proxy）", 403)

        uri = urlsplit(self.path)
        if uri.path == "/tools":
            return _error(self, "未知工具", 404)
        if not uri.path.startswith("/tools/"):
            return _error(self, "外部工具路径非法", 400)
        rest = uri.path[len("/tools/"):]
        tool_id, _, subpath = rest.partition("/")
        tool = tools_service.get(tool_id)
        if tool is None:
            return _error(self, "未知工具", 404)

        # /tools/tomato → /tools/tomato/：有了结尾斜杠，页面的相对路径才解析正确
        if not uri.path.endswith("/") and not subpath:
            tail = "?" + _tool_uri(uri.query, _PATH_SAFE + "?[]") if uri.query else ""
            return self._redirect(uri.path + "/" + tail)

        target, error = proxy_target(tool, subpath, uri.query)
        if error:
            return _error(self, error, 400)

        prefix = _proxy_prefix(tool_id)
        incoming_origin = (self.headers.get("Origin") or "").strip()
        incoming_referer = _wire_uri((self.headers.get("Referer") or "").strip(" \t"))
        req_host = self.headers.get("Host") or ""
        fwd_host = self.headers.get("X-Forwarded-Host") or ""
        if incoming_origin and not tool_origin_allowed(incoming_origin, req_host, fwd_host):
            return _error(self, "跨站请求已被拒绝：Origin 与当前面板地址不一致", 403)
        if not incoming_origin and incoming_referer and method in ("POST", "PUT", "PATCH", "DELETE"):
            ref_parts = urlparse(incoming_referer)
            ref_origin = (
                f"{ref_parts.scheme}://{ref_parts.netloc}"
                if ref_parts.scheme in ("http", "https") and ref_parts.netloc
                else "null"
            )
            if not tool_origin_allowed(ref_origin, req_host, fwd_host):
                return _error(self, "跨站请求已被拒绝：Referer 与当前面板地址不一致", 403)

        parsed_target = urlparse(target)
        upstream_origin = f"{parsed_target.scheme}://{parsed_target.netloc}"
        skip_req_headers = _HOP_BY_HOP | {
            "origin",
            "referer",
            "forwarded",
            "x-forwarded-for",
            "x-forwarded-host",
            "x-forwarded-proto",
        }
        headers: Dict[str, str] = {}
        for key, value in self.headers.items():
            if key.lower() in skip_req_headers:
                continue
            headers[key] = value
        if incoming_origin:
            headers["Origin"] = upstream_origin
        if incoming_referer:
            headers["Referer"] = rewrite_tool_referer(incoming_referer, target, prefix)
        # 上游可能按 gzip 返回，压缩后的字节没法做前缀改写，所以显式要 identity
        headers["Accept-Encoding"] = "identity"

        data: Optional[bytes] = None
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            try:
                data = self._read_raw_body() or None
            except ValueError as exc:
                return _error(self, str(exc), 413 if "过大" in str(exc) else 400)

        request = urllib.request.Request(target, data=data, headers=headers, method=method)
        try:
            with _PROXY_OPENER.open(request, timeout=PROXY_TIMEOUT) as response:
                status, raw, reply_headers = response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:      # 4xx/5xx 也要原样回给浏览器
            status, raw, reply_headers = exc.code, exc.read(), exc.headers
        except Exception as exc:  # noqa: BLE001 — 连接被拒/超时等
            return _error(self, f"连接外部工具失败：{type(exc).__name__}: {exc}", 502)

        ctype_full = reply_headers.get("Content-Type") or ""
        ctype = ctype_full.split(";")[0].strip().lower()
        encoding = (reply_headers.get("Content-Encoding") or "").strip().lower()
        attachment = reply_headers.get_content_disposition() == "attachment"
        rewritten = not attachment and ctype in _PROXY_TEXT_TYPES and encoding in ("", "identity")
        body = raw
        if rewritten:
            charset = "utf-8"
            match = re.search(r"charset=([\w\-]+)", ctype_full, re.I)
            if match:
                charset = match.group(1)
            try:
                text = raw.decode(charset, errors="replace")
            except LookupError:
                text = raw.decode("utf-8", errors="replace")
            text = rewrite_tool_body(text, prefix, tool.get("proxy_prefixes") or [])
            body = text.encode("utf-8")

        self.send_response(status)
        for key, value in reply_headers.items():
            low = key.lower()
            if low in _HOP_BY_HOP or low in ("content-length", "location", "set-cookie"):
                continue
            if rewritten and low in ("content-encoding", "content-type"):
                continue          # 重写后是 UTF-8 明文，由下面重新声明
            self.send_header(key, value)
        if rewritten:
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        location = reply_headers.get("Location")
        if location:
            self.send_header("Location", rewrite_tool_location(_wire_uri(location), str(tool["url"]), prefix))
        for cookie in (reply_headers.get_all("Set-Cookie") or []):
            self.send_header("Set-Cookie", rewrite_tool_cookie(cookie, prefix))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self) -> None:
        # An early response (for example a login challenge) may leave the
        # submitted body unread. It must not become the next HTTP request.
        if getattr(self, "_body_pending", False):
            self.send_header("Connection", "close")
        super().end_headers()

    def _dispatch(self, method: str) -> None:
        self._body_pending = method in ("POST", "DELETE")
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        # 认证优先：配置了令牌就一律校验（本机也一样，浏览器统一走 /login）。
        # 未配置令牌时退回"仅本机"，与旧行为一致。
        if self._handle_auth(path, method, query):
            return
        if not AUTH_TOKEN:
            if not self._client_is_local():
                return _error(self, "仅允许本机访问", 403)
            # 本机 Nginx 连入面板时源地址也是回环地址。避免忘配令牌就开放面板。
            if any(name in self.headers for name in (
                "Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP",
            )):
                return _error(self, "通过反向代理访问面板前，请先设置 PANEL_TOKEN 并重启面板", 403)

        if path == "/tools" or path.startswith("/tools/"):
            return self._proxy_tool(method)

        if path.startswith("/api/"):
            body: Dict[str, Any] = {}
            if method in ("POST", "DELETE"):
                # 只接受 JSON 请求体：跨站表单是简单请求，拿不到 application/json，
                # 于是这条检查顺手挡掉了 CSRF（Cookie 本身也设了 SameSite=Lax）。
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype != "application/json" and (ctype or self.headers.get("Content-Length", "0") != "0"):
                    return _error(self, "Content-Type 必须是 application/json", 415)
                try:
                    body = self._read_body()
                    self._body_pending = False
                except ValueError as exc:
                    return _error(self, str(exc), 413 if "过大" in str(exc) else 400)
            # 同一个路径可能同时注册了 GET 与 POST（例如 /api/settings/credentials）。
            # 因此方法不匹配时必须**继续找**，不能立刻返回 405 ——
            # 否则 POST 会先撞上先注册的 GET 路由，永远到不了 POST 处理函数。
            path_known = False
            for route_method, pattern, view in ROUTES:
                match = pattern.match(path)
                if not match:
                    continue
                path_known = True
                if route_method != method:
                    continue
                try:
                    return view(self, match, body, query)
                except storage.Conflict as exc:
                    return _error(self, str(exc), 409)
                except (RequestError, covers.Error, styles.StyleError, memory.MemoryInputError,
                        editor_service.EditorError, epub_service.EpubError) as exc:
                    return _error(self, str(exc), 400)
                except (BrokenPipeError, ConnectionResetError):
                    return
                except OSError as exc:
                    return _error(self, f"文件操作失败，请检查权限和剩余空间。{exc}", 500)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return _error(self, f"{type(exc).__name__}: {exc}", 500)
            if path_known:
                return _error(self, f"方法不允许：{method} {path}", 405)
            return _error(self, f"未知接口: {path}", 404)

        if method != "GET":
            return _error(self, "方法不允许", 405)
        if path in ("/", "/index.html"):
            return self._serve_file(STATIC_DIR / "index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/"):])
        # 单页应用：未知路径回落到首页
        return self._serve_file(STATIC_DIR / "index.html")

    def _serve_static(self, relative: str) -> None:
        relative = relative.lstrip("/")
        target = (STATIC_DIR / relative).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            return _error(self, "非法路径", 403)
        if not target.is_file():
            return _error(self, "文件不存在", 404)
        return self._serve_file(target)

    def _serve_file(self, path: Path) -> None:
        if not path.is_file():
            return _error(self, "页面不存在", 404)
        data = path.read_bytes()
        mime, _ = mimetypes.guess_type(str(path))
        self.send_response(200)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")


# ---------------------------------------------------------------------------

def serve(host: str = "127.0.0.1", port: int = 8897, open_browser: bool = False,
          token: str = "", tool_proxy: bool = True) -> None:
    global AUTH_TOKEN, TOOL_PROXY_ENABLED
    AUTH_TOKEN = (token or "").strip()
    TOOL_PROXY_ENABLED = bool(tool_proxy)

    # 首次运行时工作区可能还不存在：建出来，面板与导入都能直接用。
    try:
        library.workspace_root().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    httpd = ThreadingHTTPServer((host, port), PanelHandler)
    httpd.daemon_threads = True
    shown = "127.0.0.1" if is_loopback_host(host) else host
    url = f"http://{shown}:{port}/"
    print(f"[面板] 项目目录: {_PROJECT_ROOT}")
    print(f"[面板] 工作区:   {library.workspace_root()}")
    print(f"[面板] 地址:   {url}")
    if AUTH_TOKEN:
        print(f"[面板] 已启用访问令牌。首次打开（或换浏览器）：{url}?token=<令牌>")
    else:
        print("[面板] 未设置访问令牌：仅接受本机（127.0.0.1）来源。")
    if TOOL_PROXY_ENABLED:
        print("[面板] 外部工具反代: 已启用（/tools/<id>/）")
    else:
        print("[面板] 外部工具反代: 已关闭（--no-tool-proxy）")
    print("[面板] Ctrl+C 停止")
    if open_browser:
        # 带令牌时把一次性登录链接给浏览器，省去手输。
        target = f"{url}?token={quote(AUTH_TOKEN)}" if AUTH_TOKEN else url
        threading.Timer(0.6, lambda: webbrowser.open(target)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[面板] 已停止")
    finally:
        httpd.server_close()


def main(argv: Optional[List[str]] = None) -> int:
    env_host = (os.environ.get("PANEL_HOST") or "").strip()
    env_port = (os.environ.get("PANEL_PORT") or "").strip()
    env_token = (os.environ.get("PANEL_TOKEN") or "").strip()

    parser = argparse.ArgumentParser(
        description="网文项目 Web 面板（默认仅本机；远程访问必须设置访问令牌）")
    parser.add_argument("--host", default=env_host or "127.0.0.1",
                        help="监听地址（默认 127.0.0.1；云服务器用 0.0.0.0，需配 --token）")
    parser.add_argument("--port", type=int, default=int(env_port) if env_port.isdigit() else 8897,
                        help="监听端口（默认 8897）")
    parser.add_argument("--token", default=env_token,
                        help="访问令牌（也可用环境变量 PANEL_TOKEN）；远程访问必填")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    parser.add_argument("--no-tool-proxy", dest="tool_proxy", action="store_false",
                        help="关闭 /tools/<id>/ 反向代理（侧栏入口改为直连外部工具地址）")
    parser.add_argument("--tool-proxy", dest="tool_proxy", action="store_true",
                        help="启用外部工具反向代理（默认；也可用 PANEL_TOOL_PROXY=1）")
    parser.set_defaults(tool_proxy=(os.environ.get("PANEL_TOOL_PROXY") or "1").strip().lower()
                        not in ("0", "false", "no", "off"))
    args = parser.parse_args(argv)

    token = (args.token or "").strip()
    if not is_loopback_host(args.host) and not token:
        print("[错误] 监听非本机地址时必须设置访问令牌，否则面板会对公网裸奔。",
              file=sys.stderr)
        print("       例如： PANEL_TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))') \\",
              file=sys.stderr)
        print("              .venv/bin/python webpanel/server.py --host 0.0.0.0", file=sys.stderr)
        return 2

    serve(args.host, args.port, args.open, token, args.tool_proxy)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
