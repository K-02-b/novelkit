#!/usr/bin/env python3
"""按书内阅读顺序拆分 EPUB，使用与面板相同的简介和正文建议。

    python scripts/split_epub.py book.epub
    python scripts/split_epub.py book.epub -o works/my-novel
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from novelkit.epub_order import read_documents  # noqa: E402
from novelkit import config, storage  # noqa: E402

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DEPENDENCY = 3


def extract_chapters(epub_path: str, output_dir: str) -> int:
    try:
        from ebooklib import epub
        import bs4  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 取决于本机环境
        print(f"缺少依赖 ebooklib / beautifulsoup4：{exc}", file=sys.stderr)
        print("请先执行：.venv/bin/pip install -r requirements.txt", file=sys.stderr)
        return EXIT_DEPENDENCY

    if not os.path.exists(epub_path):
        print(f"错误: 找不到文件 '{epub_path}'", file=sys.stderr)
        return EXIT_ERROR

    try:
        book = epub.read_epub(epub_path)
        items, texts, intro, start = read_documents(book)
        body = [item["index"] for item in items
                if not item["empty"] and not item["toc"] and not item["extra"] and item["index"] >= start]
        if not body:
            print("没有可导出的正文，请通过面板手工选取条目。", file=sys.stderr)
            return EXIT_ERROR
        folder = Path(output_dir)
        files = {}
        if intro is not None:
            files[folder / "0_origin.txt"] = texts[intro]
        for number, index in enumerate(body, 1):
            files[folder / f"{number}_origin.txt"] = texts[index]
        storage.replace_many(files)
        for path in files:
            print(f"已导出 {path.name}")

    except Exception as exc:  # noqa: BLE001
        print(f"读取 EPUB 文件时发生致命错误: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把 EPUB 拆成一章一个 txt（面板「导入 EPUB」的简化版）。")
    parser.add_argument("input", help="输入的 EPUB 文件路径")
    parser.add_argument("-o", "--output", default=None,
                        help="输出目录（默认 works/<EPUB 文件名>）")
    args = parser.parse_args(argv)

    output = args.output or str(config.workspace_root() / Path(args.input).stem)
    return extract_chapters(args.input, output)


if __name__ == "__main__":
    raise SystemExit(main())
