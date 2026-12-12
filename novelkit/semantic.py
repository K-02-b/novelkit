"""Optional local Chinese paragraph retrieval. No network, remote code, or pickle files.

The model and tokenization are pinned because cached floats are only comparable
within one encoder. Reconstruct passages from the live book after checking its digest.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

from . import config, storage, text

REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}
CACHE = ".semantic"
# Bump when changing model, tokenization, normalization or passage boundaries.
_HEADER = b"NK-BGE-ZH-1\n"
_DIM = 512
_lock = threading.Lock()


class SemanticError(ValueError):
    pass


def model_dir():
    default = config.PROJECT_ROOT / "models" / "bge-small-zh-v1.5"
    return (
        Path(config.get_env("NOVELKIT_EMBEDDING_DIR") or default).expanduser().resolve()
    )


def status(work):
    directory = model_dir()
    folder = work / CACHE
    model = all((directory / name).is_file() for name in FILES)
    installed = model and all(
        importlib.util.find_spec(p) for p in ("tokenizers", "numpy", "onnxruntime")
    )
    return {
        "model": model,
        "ready": installed,
        "indexed": bool(
            folder.is_dir()
            and not folder.is_symlink()
            and next(folder.glob("*.bin"), None)
        ),
    }


class Encoder:
    """BGE's normalized CLS vector, using CPU inference on bounded batches."""

    def __init__(self, directory):
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise SemanticError(
                "请先安装 requirements-semantic.txt 中的本地检索依赖"
            ) from exc
        files = {}
        for name, expected in FILES.items():
            try:
                data = (directory / name).read_bytes()
            except OSError as exc:
                raise SemanticError(f"找不到本地向量模型文件 {name}") from exc
            if hashlib.sha256(data).hexdigest() != expected:
                raise SemanticError(f"本地向量模型校验失败，请核对 {name} 的版本")
            files[name] = data
        self.np = np
        self.tokenizer = Tokenizer.from_str(files["tokenizer.json"].decode("utf-8"))
        self.tokenizer.enable_truncation(max_length=192)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            files["onnx/model_quantized.onnx"],
            options,
            providers=["CPUExecutionProvider"],
        )

    def encode(self, passages):
        np = self.np
        vectors = []
        for start in range(0, len(passages), 16):
            items = self.tokenizer.encode_batch(passages[start : start + 16])
            feeds = {
                name: np.asarray(
                    [getattr(item, attr) for item in items], dtype=np.int64
                )
                for name, attr in (
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                )
            }
            features = self.session.run(["last_hidden_state"], feeds)[0][:, 0, :]
            vectors.append(
                features
                / np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1e-9)
            )
        return np.vstack(vectors)


@lru_cache(maxsize=1)
def _encoder(directory):
    return Encoder(directory)


def segments(value):
    """Keep complete sentences together. Never cross a chapter boundary."""
    pieces, group = [], ""
    for part in re.split(r"(?<=[。！？!?])(?=[^」』”’])|\n+", value):
        part = part.strip()
        if not part:
            continue
        if len(group) + len(part) >= 132 and group:
            pieces.append(group)
            group = ""
        while len(part) > 156:
            pieces.append(part[:150])
            part = part[135:]
        group = (group + " " + part).strip()
    if group:
        pieces.append(group)
    return pieces


def _signature(raw):
    return _HEADER + hashlib.sha256(raw.encode()).digest()


def _read(path, raw):
    if path.is_symlink() or path.parent.is_symlink():
        return None
    try:
        with path.open("rb") as fd:
            signature = _signature(raw)
            if fd.read(len(signature)) != signature:
                return None
            expected = fd.read(32)
            data = fd.read()
    except OSError:
        return None
    if (
        data
        and len(data) % (2 * _DIM) == 0
        and hashlib.sha256(data).digest() == expected
    ):
        return data
    return None


def _publish(work, number, raw, data, identity):
    folder = work / CACHE
    with storage.locked():
        if (
            folder.is_symlink()
            or not work.is_dir()
            or not os.path.samestat(work.stat(), identity)
        ):
            raise storage.Conflict("作品或索引目录已变动，请重新生成")
        if text.read_text(str(work / f"{number}_origin.txt"), "") != raw:
            raise storage.Conflict(f"第 {number} 章已修改，请重新生成")
        folder.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
            path = Path(f.name)
            try:
                f.write(_signature(raw) + hashlib.sha256(data).digest() + data)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        try:
            os.replace(path, folder / f"{number}.bin")
        finally:
            path.unlink(missing_ok=True)


def build(work, progress=print):
    """Incremental, resumable. Only the CLI indexing job writes caches."""
    identity = work.stat()
    model = _encoder(model_dir())
    numbers = text.chapter_files(str(work), "_origin.txt")
    changed = 0
    for i, number in enumerate(numbers, 1):
        raw = text.read_text(str(work / f"{number}_origin.txt"), "")
        parts = segments(raw)
        if parts and _read(work / CACHE / f"{number}.bin", raw) is None:
            vectors = model.encode(parts).astype("<f2").tobytes()
            _publish(work, number, raw, vectors, identity)
            changed += 1
        progress(f"[{i}/{len(numbers)}] 第 {number} 章 · 已更新 {changed} 章")
    return changed


def rank(work, chapters, source, current, scope):
    """Rank modest-sized sections of the source independently; require valid live text."""
    eligible = [
        (n, raw)
        for n, raw in chapters
        if n != current and (scope == "all" or (n < current) == (scope == "past"))
    ]
    folder = work / CACHE
    if not folder.is_dir() or folder.is_symlink():
        raise SemanticError("尚未建立本地向量索引，已使用常规检索")
    parts = segments(source)
    if len(parts) > 8:
        parts = [parts[round(i * (len(parts) - 1) / 7)] for i in range(8)]
    if not parts or not eligible:
        return [], 0
    with _lock:
        encoder = _encoder(model_dir())
        np = encoder.np
        # Short web-novel passages are text-to-text retrieval, not generated search questions.
        queries = encoder.encode(parts)
        hits = []
        stale = 0
        for chapter, raw in eligible:
            data = _read(folder / f"{chapter}.bin", raw)
            if data is None:
                stale += 1
                continue
            matrix = (
                np.frombuffer(data, dtype="<f2").reshape((-1, _DIM)).astype(np.float32)
            )
            scores = np.max(matrix @ queries.T, axis=1)
            idx = int(np.argmax(scores))
            value = float(scores[idx])
            if not np.isfinite(value):
                continue
            hits.append((value, chapter, idx, len(scores), raw))
    results = []
    for score, chapter, idx, count, raw in sorted(hits, reverse=True)[:14]:
        passages = segments(raw)
        if len(passages) == count:
            results.append((score, chapter, passages[idx]))
    return results, stale


def choose(ranked, source, existing):
    """Prefer silence when a scene is only generically similar.

    A named or lexical match can corroborate a vector hit. A pure paraphrase
    must stand out from the next chapter, which reduces topic-only matches.
    Thresholds are for this exact encoder; scores are not probabilities.
    """
    from .signals import cosine, phrases

    picked = []
    query = phrases(source)
    if len(query) < 3:
        return picked
    used = [phrases(t) for t in existing]
    for i, (score, chapter, snippet) in enumerate(ranked[:4]):
        if len(picked) >= 2:
            break
        terms = phrases(snippet)
        if not terms or any(
            cosine(t, terms) > 0.65 or len(terms & t) >= 0.8 * min(len(t), len(terms))
            for t in used
            if len(t) >= 3
        ):
            continue
        margin = score - ranked[1][0] if i == 0 and len(ranked) > 1 else 0
        supported = len(terms & query) >= 2 and score >= 0.58
        distinct = i == 0 and (
            score >= 0.74
            or (score >= 0.60 and margin >= 0.06)
            or (score >= 0.54 and margin >= 0.10 and len(ranked) >= 4)
        )
        if not supported and not distinct:
            continue
        if snippet.strip() in source:
            continue
        picked.append((chapter, snippet))
        used.append(terms)
    return picked
