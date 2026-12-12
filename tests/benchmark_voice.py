"""Probe long-range voice and identity on original synthetic material. Offline by default."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import llm, memory, storage
from scripts import translate

SCENE = "“别慌，我来。”九爷脱下自己的外套，披在孩子肩上，挽起袖子。"
CONTRAST = """小姑娘攥着鞋带，急得快哭了。
“别慌，我来。”九爷轻声说，蹲下去替她系好。
轮到那个克扣工钱的管事了。他还在忙着把账本往抽屉里藏。
“别慌，我来。”九爷冷笑一声，从他手里一把抽走了账本。"""
PROFILES = [
    (
        "she/her",
        "人人都叫她九爷。她是船主唯一的女儿，遇事从不慌张。\n“别慌，我来。”她接过小伙子手里的缆绳。",
        'They all called her Boss Nine. The shipowner’s only daughter never lost her nerve.\n"Steady now. My turn." She took the rope from the boy.',
        "对孩子放轻声音，给出简短指引。对无礼的成年人说话简短强硬。",
    ),
    (
        "he/him",
        "人人都叫他九爷。他是船主唯一的儿子，说话总带着笑意。\n“别慌，我来。”他接过小伙子手里的缆绳。",
        'They all called him Boss Nine. The shipowner’s only son always spoke with a grin.\n"Relax, kid. Watch me." He took the rope from the boy.',
        "安慰别人时口吻轻松自信，常带笑意。",
    ),
]


def simulate(work, number, profile, scene):
    pronouns, origin, english, voice = profile
    work.mkdir()
    (work / "1_origin.txt").write_text(origin, encoding="utf-8")
    (work / "1_translated.txt").write_text(english, encoding="utf-8")
    (work / "glossary_1.json").write_text(
        json.dumps({"fixed_terms": {"九爷": "Boss Nine"}}), encoding="utf-8"
    )
    for i in range(2, number):
        (work / f"{i}_origin.txt").write_text(
            f"第{i}次落潮时，摆渡船驶过了旧灯塔。天还没亮，沉在岸边的小船渐渐露出船舷。",
            encoding="utf-8",
        )
        (work / f"{i}_translated.txt").write_text(
            f"At low tide on day {i}, the ferry passed the old lighthouse.\n"
            "Daylight was still a long way off. Along the shore, the gunwales of the sunken boats were starting to show.",
            encoding="utf-8",
        )
    (work / f"{number}_origin.txt").write_text(scene, encoding="utf-8")
    data = memory.update(
        work,
        {
            "version": "empty",
            "action": "save",
            "card": {
                "name": "九爷",
                "chapter": 1,
                "pronouns": pronouns,
                "voice": voice,
            },
        },
    )
    memory.update(
        work,
        {
            "action": "remember",
            "version": data["version"],
            "chapter": 1,
            "rows": [2],
            "chapter_version": storage.version(work, 1),
        },
    )


def probe(number, profile, live, omit, scene):
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder) / "story"
        simulate(work, number, profile, scene)
        params = [
            "--dir",
            str(work),
            "--chapter",
            str(number),
            "--rag",
            "--no-rag-ask",
            "--temp",
            "0",
            "--retries",
            "0",
        ]
        if omit:
            params.append("--no-memory")
        if not live:
            params.append("--dry-run")
        print(f"\nChapter {number}, {profile[0]}, memory={not omit}")
        empty = work.parent / "empty.json"
        empty.write_text("{}", encoding="utf-8")
        with patch.object(translate, "GLOBAL_GLOSSARY", empty):
            engine = translate.Translator(translate.build_parser().parse_args(params))
            if live:
                engine.client = llm.create_client(
                    base_url=engine.args.base_url, timeout=engine.args.timeout
                )
            try:
                result = engine.translate_chapter(number)
            except (storage.Conflict, llm.ResponseParseError) as exc:
                print("Rejected", exc)
                for path in (work.parent / ".pending").glob(f"story-{number}-*.txt"):
                    print("Candidate", path.read_text(encoding="utf-8"))
                return False
            finally:
                if engine.client:
                    engine.client.close()
        if live:
            print((work / f"{number}_translated.txt").read_text(encoding="utf-8"))
        return result.status in ("ok", "dry-run")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--chapters", nargs="+", type=int, default=[30, 100, 300])
    cli.add_argument(
        "--live",
        action="store_true",
        help="Send synthetic scenes to the configured provider. Two translations per chapter number, charges may apply.",
    )
    cli.add_argument(
        "--no-memory", action="store_true", help="Compare with retrieval alone"
    )
    cli.add_argument(
        "--contrast",
        action="store_true",
        help="Repeat one line with a child and a dishonest adult as listeners",
    )
    args = cli.parse_args()
    if any(n < 2 or n > 1000 for n in args.chapters):
        cli.error("Use chapter numbers between 2 and 1000.")
    outcomes = [
        probe(
            n, profile, args.live, args.no_memory, CONTRAST if args.contrast else SCENE
        )
        for n in args.chapters
        for profile in PROFILES
    ]
    return 0 if all(outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
