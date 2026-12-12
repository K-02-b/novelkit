"""Build or refresh the optional local Chinese semantic index for one book."""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import config, semantic, storage


def fetch_model(folder):
    """Only run on explicit CLI request. No book, settings or key is transmitted."""
    base = (
        f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{semantic.REVISION}/"
    )
    for name, digest in semantic.FILES.items():
        target = folder / name
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError(f"模型位置不能是符号链接，请检查 {target}")
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError(f"已有文件版本不符，请先移走 {target}")
            continue
        print(f"从 Hugging Face 下载并校验 {name}", flush=True)
        with urlopen(base + name, timeout=90) as response:
            data = response.read(32 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"{name} 校验失败，未保存，请检查网络或手动下载")
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("xb") as output:
            try:
                output.write(data)
                output.flush()
            except BaseException:
                output.close()
                target.unlink(missing_ok=True)
                raise
    print(f"模型文件已校验 · {folder}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="为作品的中文原文生成本地向量索引，仅处理尚未缓存或有修改的章节。"
    )
    parser.add_argument("--dir", help="作品目录或名称，建索引时必填")
    parser.add_argument(
        "--fetch-model",
        action="store_true",
        help="从 Hugging Face 获取指定版本的中文向量模型，约 24 MB",
    )
    args = parser.parse_args(argv)
    if not (args.dir or args.fetch_model):
        parser.error("请指定 --dir 或 --fetch-model")
    try:
        if args.fetch_model:
            fetch_model(semantic.model_dir())
            if not args.dir:
                return 0
        work = config.resolve_work_dir(args.dir)
        if not work.is_dir():
            parser.error("找不到作品")
        count = semantic.build(work, progress=lambda line: print(line, flush=True))
    except (OSError, ValueError, storage.Conflict) as exc:
        print(f"准备本地检索失败，{exc}", file=sys.stderr)
        return 1
    print(f"向量索引已就绪 · 更新 {count} 章")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
