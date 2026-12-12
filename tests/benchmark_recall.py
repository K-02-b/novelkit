"""Measure term and evidence-marker hits in a local copy of Gutenberg #23962, #24264 or #23950.

The script only reads local data and calls no chat model. See docs/continuity.md.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novelkit import config, glossary, rag

# Each prompt is newly written. It contains a single target term, not its answer.
TASKS = [
    (
        "金箍棒",
        "他把金箍棒往肩上一扛，竟像没分量似的。",
        "这件兵器的重量",
        "一万三千五百",
    ),
    ("八戒", "八戒一听见师父唤他法名就慌了。", "八戒的法名", "悟能"),
    ("沙和尚", "沙和尚又梦见从前在天宫当差的日子。", "当年官职", "卷帘"),
    (
        "弼马温",
        "一听又有人叫他弼马温，他气得脸都红了。",
        "这个官的品级",
        "未入流|没有品|无品|不入流|没品|最小|末等",
    ),
    ("五行山", "他们提起了五行山后来的名字。", "后来的山名", "两界山"),
    ("花果山", "他想起了花果山所在的国度。", "所属国", "傲来"),
    ("水帘洞", "他又念起水帘洞石碣上的下联。", "石碣下联", "水帘洞洞天"),
    (
        "人参果",
        "人参果要等多久才开一次花？",
        "开花周期",
        "三千年.{0,8}花|三千岁.{0,8}花",
    ),
    ("幌金绳", "谁想那幌金绳在主人手上另有用处。", "原本用途", "勒袍|腰带|束腰|系袍"),
    ("芭蕉扇", "他拿到芭蕉扇，正要上山救急。", "在哪座山灭火", "火焰山"),
    ("兜率宫", "他到了兜率宫，忙去拜见宫主人。", "主人", "老君|道祖"),
    ("红孩儿", "听说那人是红孩儿的父亲。", "父亲", "牛魔王"),
    ("善财童子", "原来善财童子早先是个妖王。", "原先身份", "红孩儿|圣婴"),
    ("二郎真君", "众人要去二郎真君的住处。", "住处", "灌江|灌口"),
    ("白龙马", "白龙马终于见到了父王。", "其父是哪个龙王", "西海"),
    ("定风丹", "他记起送他定风丹的那位菩萨。", "授予者", "灵吉"),
    ("高老庄", "高老庄地处哪一国？", "所属国", "乌斯藏"),
    ("流沙河", "他问流沙河究竟有多宽。", "河宽", "八百|八百里"),
    ("人种袋", "人种袋物归原主。", "主人", "弥勒|东来佛"),
    ("猪刚鬣", "猪刚鬣又摆起了当年的官威。", "当年的职位", "天蓬"),
    ("黄风怪", "黄风怪这回现了原形。", "本相", "貂鼠|黄毛貂"),
    ("紧箍咒", "他终于记起紧箍咒的另一个名字。", "别名", "定心真言|定心咒"),
    ("镇元大仙", "他们又到了镇元大仙的道观。", "道观名字", "五庄观"),
    ("黑熊精", "黑熊精想起当年偷走的那件宝物。", "当年偷了什么", "袈裟|佛衣"),
]

# Second development book for short names and noisy candidate boundaries.
RED_TASKS = [
    ("林黛玉", "她想起了林黛玉的父亲。", "父亲", "如海"),
    (
        "贾宝玉",
        "众人说起贾宝玉出生时嘴里含着什么。",
        "出生时所衔之物",
        "衔.{0,12}玉|含.{0,10}玉|通灵宝玉",
    ),
    ("薛宝钗", "薛宝钗又要服那丸药了。", "药名", "冷香丸"),
    ("王熙凤", "王熙凤的丈夫一时还不曾回来。", "丈夫", "贾琏|琏二爷"),
    ("贾元春", "她提起贾元春在宫里受封的名号。", "封号", "贤德妃"),
    ("史湘云", "她想起史湘云身上佩的那件金饰。", "金饰", "麒麟"),
    ("秦可卿", "秦可卿的公公是谁？", "公公", "贾珍|珍大爷"),
    ("李纨", "李纨一心惦记着自己的儿子。", "儿子", "贾兰|兰儿|兰哥"),
    ("袭人", "袭人从前那个名字倒也好听。", "原名", "珍珠|蕊珠"),
    ("晴雯", "晴雯在病里替他补的那件衣裳呢？", "衣物", "雀金|孔雀裘|孔雀金"),
    ("鸳鸯", "鸳鸯不肯给那人做妾。", "对方", "贾赦|大老爷"),
    ("香菱", "香菱小时候原叫什么名字？", "原名", "英莲"),
    ("小红", "她又问起小红的父亲。", "父亲", "林之孝"),
    ("巧姐", "巧姐这个名字是谁给起的？", "取名人", "刘姥姥"),
    ("紫鹃", "紫鹃打发人回去取她家姑娘的衣裳。", "服侍的姑娘", "黛玉|林姑娘"),
    ("平儿", "平儿悄悄向她家奶奶回了这句话。", "服侍的奶奶", "凤姐|熙凤|琏二奶奶"),
    ("潇湘馆", "他们绕到潇湘馆去看那里的主人。", "居住者", "黛玉|林姑娘|潇湘妃子"),
    ("蘅芜苑", "她想起当年住在蘅芜苑的姑娘。", "居住者", "宝钗|宝丫头|宝姑娘|蘅芜君"),
    ("秋爽斋", "秋爽斋原是谁的住处？", "居住者", "探春|三姑娘"),
    ("栊翠庵", "她又到栊翠庵去找那位带发修行的人。", "修行者", "妙玉"),
    ("怡红公子", "诗社里称作怡红公子的那人也来了。", "本名", "宝玉|宝二爷"),
    ("蕉下客", "蕉下客是哪个姑娘的别号？", "本名", "探春|三姑娘"),
    ("稻香老农", "她在诗稿末尾看到了稻香老农的署名。", "本名", "李纨|李氏|李宫裁"),
    ("枕霞旧友", "枕霞旧友写的诗她也读过。", "本名", "湘云|史大姑娘|云妹妹"),
]

# Held out from retrieval tuning. Keep the prompts, targets and markers together.
KINGDOMS_TASKS = [
    ("刘备", "那人打听刘备的家乡。", "籍贯", "涿郡|涿县|涿州"),
    ("关羽", "关羽想起了自己早先用过的那个字。", "原字", "长生"),
    ("张飞", "张飞当年的生意做得可好？", "早年营生", "卖酒|屠猪|屠豕|屠户"),
    ("曹操", "曹操听见有人喊他的小名，忽地回头。", "小名", "阿瞒"),
    ("孙权", "有人问起孙权的父亲。", "父亲", "孙坚|文台"),
    ("周瑜", "周瑜的夫人也在席间。", "妻子", "小乔|小桥"),
    ("诸葛亮", "诸葛亮早年隐居在哪里？", "隐居地", "隆中|南阳"),
    ("赵云", "赵云提起自己的故乡。", "籍贯", "常山|真定"),
    ("马超", "马超一想到生父，便再也坐不住了。", "父亲", "马腾|寿成"),
    ("黄忠", "黄忠的字是什么？", "表字", "汉升|汉昇"),
    ("吕布", "吕布又想起自己最初认的义父。", "最早的义父", "丁原|建阳"),
    ("貂蝉", "貂蝉的养父是何人？", "养父", "王允|子师"),
    ("徐庶", "徐庶出场时曾经用过另一个名字。", "化名", "单福"),
    ("姜维", "姜维原是哪一郡的人？", "籍贯", "天水|冀县"),
    ("邓艾", "邓艾说话时有个老毛病。", "说话的特征", "口吃|口讷|口拙|艾艾"),
    ("马谡", "马谡那位眉间有白毛的兄长呢？", "兄长", "马良|季常"),
    ("凤雏", "众人一听凤雏的名号便明白了。", "本名", "庞统|士元"),
    ("水镜先生", "水镜先生原来姓什么？", "本名", "司马徽|德操"),
    ("虎痴", "原来他就是人称虎痴的那个人。", "本名", "许褚|仲康"),
    ("小霸王", "江东的小霸王究竟是谁？", "本名", "孙策|伯符"),
    ("江东二乔", "说起江东二乔，哪一个是姐姐？", "姐姐", "大乔|大桥"),
    ("长阪坡", "他又说起长阪坡救下的那个孩子。", "获救的孩子", "阿斗|刘禅|后主"),
    ("白帝城", "白帝城托孤时，先主把孩子托付给了谁？", "托孤对象", "孔明|诸葛亮"),
    ("桃园", "桃园里结义的到底有几个人？", "人数", "三人|三兄弟|三结义"),
]
BOOKS = {
    "journey": (100, TASKS),
    "red": (120, RED_TASKS),
    "kingdoms": (120, KINGDOMS_TASKS),
}

# Recorded once from Qwen3-4B-Instruct-2507. Only Journey used the baseline for nomination.
# Replay the identical proposals rather than mixing ranking and sampling effects.
PROPOSALS = {
    "journey": {
        "金箍棒": ["金箍棒"],
        "八戒": ["八戒"],
        "沙和尚": [],
        "弼马温": ["弼马温"],
        "五行山": ["五行山"],
        "花果山": ["花果山"],
        "水帘洞": ["水帘洞", "石碣"],
        "人参果": ["人参果"],
        "幌金绳": ["幌金绳"],
        "芭蕉扇": ["芭蕉扇"],
        "兜率宫": ["兜率宫"],
        "红孩儿": ["红孩儿"],
        "善财童子": ["善财童子"],
        "二郎真君": ["二郎真君"],
        "白龙马": ["白龙马"],
        "定风丹": ["定风丹"],
        "高老庄": [],
        "流沙河": [],
        "人种袋": ["人种袋"],
        "猪刚鬣": ["猪刚鬣"],
        "黄风怪": ["黄风怪"],
        "紧箍咒": ["紧箍咒"],
        "镇元大仙": ["镇元大仙"],
        "黑熊精": ["黑熊精"],
    },
    "red": {
        "林黛玉": ["林黛玉"],
        "贾宝玉": ["贾宝玉"],
        "薛宝钗": [],
        "王熙凤": [],
        "贾元春": ["贾元春"],
        "史湘云": ["史湘云"],
        "秦可卿": [],
        "李纨": [],
        "袭人": ["袭人"],
        "晴雯": ["晴雯"],
        "鸳鸯": [],
        "香菱": ["香菱"],
        "小红": [],
        "巧姐": ["巧姐"],
        "紫鹃": [],
        "平儿": [],
        "潇湘馆": [],
        "蘅芜苑": ["蘅芜苑"],
        "秋爽斋": ["秋爽斋"],
        "栊翠庵": ["栊翠庵"],
        "怡红公子": ["怡红公子"],
        "蕉下客": ["蕉下客"],
        "稻香老农": ["稻香老农"],
        "枕霞旧友": ["枕霞"],
    },
    "kingdoms": {
        "刘备": [],
        "关羽": ["那个字"],
        "张飞": [],
        "曹操": [],
        "孙权": [],
        "周瑜": [],
        "诸葛亮": [],
        "赵云": [],
        "马超": ["马超"],
        "黄忠": [],
        "吕布": ["义父"],
        "貂蝉": [],
        "徐庶": ["徐庶"],
        "姜维": [],
        "邓艾": [],
        "马谡": ["马谡", "白毛"],
        "凤雏": ["凤雏"],
        "水镜先生": ["水镜先生"],
        "虎痴": ["虎痴"],
        "小霸王": ["小霸王"],
        "江东二乔": ["江东二乔"],
        "长阪坡": [],
        "白帝城": ["白帝城", "先主"],
        "桃园": ["桃园"],
    },
}
FULL_PROPOSALS = [
    "孙行者",
    "猪悟能",
    "沙悟净",
    "白马",
    "净坛使者",
    "金身罗汉",
    "八部天龙马",
    "旃檀功德佛",
    "斗战胜佛",
    "五圣",
]

# Scenes from an unrelated contemporary story. No supporting passage in this
# book is expected. Count any excerpt, without giving credit for staying silent.
UNRELATED = [
    "她把购物车推到了自助收银台。",
    "他关掉了手机的飞行模式。",
    "林遥正在候机楼里排队。",
    "地铁站的自动扶梯坏了。",
    "他在冰箱里找到一盒过期的酸奶。",
    "她把账单转发到了项目组的邮箱。",
    "球场上响起终场哨，比分定格在三比零。",
    "请把画面切到二号摄像机。",
    "他的公交卡里只剩两块钱。",
    "直到电影散场，隔壁座位始终空着。",
    "她用磨豆机给自己做了一杯咖啡。",
    "他换掉了显卡，电脑还是开不了机。",
    "我昨天就寄出了那份简历。",
    "今晚的演唱会因为台风取消了。",
    "这份保险不包含门诊费用。",
    "她走进电梯，按下了负一楼。",
    "耳机里传来播音员熟悉的声音。",
    "空调遥控器落在沙发底下了。",
    "他在便利店门口等出租车。",
    "这张照片是她用胶片相机拍的。",
]


def split_book(path, work, *, book="journey"):
    from opencc import OpenCC

    raw = path.read_bytes()
    print("SHA-256", hashlib.sha256(raw).hexdigest())
    converter = OpenCC("t2s")
    data = raw.decode("utf-8").split("*** END OF THE PROJECT")[0]
    if book == "kingdoms":
        chapters = re.split(
            r"(?m)^[　 \t]*(?=第[零○〇一二三四五六七八九十百]{1,5}回：)", data
        )[1:]
        if len(chapters) != 120:
            raise ValueError("Expected all 120 chapters of Project Gutenberg #23950")
    elif book == "red":
        # The source repeats the heading of chapter 45 and uses 零 for 100+.
        data = re.sub(r"(?ms)^第四十五回.{0,160}?(?=^第四十五回)", "", data)
        data = re.sub(r"(?m)^-{5,}\r?$", "", data).replace("．", "。")
        chapters = re.split(
            r"(?m)^[　 \t]*(?=第[零〇一二三四五六七八九十百]{1,5}回\s)", data
        )[1:]
        if len(chapters) != 120:
            raise ValueError("Expected all 120 chapters of Project Gutenberg #24264")
    else:
        chapters = re.split(
            r"(?m)^[　 \t]*(?=第[第〇一二三四五六七八九十]{1,4}回\s+)", data
        )[1:]
        if len(chapters) != 100:
            raise ValueError("Expected all 100 chapters of Project Gutenberg #23962")
    for i, chapter in enumerate(chapters, 1):
        items = []
        for line in chapter.strip().splitlines():
            s = line.strip()
            if not s:
                if items and items[-1]:
                    items.append("")
            elif (
                not items
                or not items[-1]
                or line[0].isspace()
                or items[-1][-1] in "。！？？」"
            ):
                items.append(s)
            else:
                items[-1] += s
        content = (
            converter.convert("\n".join(filter(None, items)))
            .replace("﹔", "；")
            .replace("﹕", "：")
        )
        (work / f"{i}_origin.txt").write_text(content, encoding="utf-8")


def measure(work, *, vectors=False, verbose=False, book="journey", evidence=False):
    args = {"semantic": True} if vectors else {}
    engine = rag.TermResearcher(str(work), scope="all", **args)
    store = glossary.GlossaryStore(str(work), str(config.GLOBAL_GLOSSARY_PATH))
    chapters, tasks = BOOKS[book]
    current = chapters + 1
    terms = store.merged_for_translation(current)
    for mode in ("local", "given", "replay"):
        target = marker = joint = characters = 0
        for term, q, fact, pattern in tasks:
            extras = {"local": [], "given": [term], "replay": PROPOSALS[book][term]}[
                mode
            ]
            matches = engine.research(
                q,
                store.filter_for_content(terms, q),
                current_chapter=current,
                extra_terms=extras,
            )
            rendered = engine.render(matches)
            characters += len(rendered)
            root = ET.fromstring(rendered or "<empty/>")
            snippets = [
                s.text or ""
                for group in root.findall("term")
                if group.get("word") == term
                for s in group.findall("past")
            ]
            hit = any(re.search(pattern, s.text or "") for s in root.findall(".//past"))
            linked = any(re.search(pattern, x) for x in snippets)
            target += bool(snippets)
            marker += hit
            joint += linked
            if evidence:
                for s in root.findall(".//past"):
                    if re.search(pattern, s.text or ""):
                        print(mode, term, fact, s.get("chapter"), s.text)
            if verbose:
                print(
                    mode,
                    term,
                    "term",
                    int(bool(snippets)),
                    "marker",
                    int(hit),
                    "same term",
                    int(linked),
                )
        print(
            f"{mode}: n={len(tasks)} term={target} marker={marker} within_term={joint} chars={characters}"
        )
    unexpected = 0
    for query in UNRELATED:
        matches = engine.research(
            query,
            store.filter_for_content(terms, query),
            current_chapter=current,
        )
        root = ET.fromstring(engine.render(matches) or "<empty/>")
        if root.findall(".//past"):
            unexpected += 1
            if verbose:
                print("unexpected", query, [item.term for item in matches])
    print(f"unrelated: n={len(UNRELATED)} returned_passages_in={unexpected}")
    if book != "journey":
        return
    chapter = (work / "100_origin.txt").read_text(encoding="utf-8")
    for mode, extras in (("local", []), ("replay", FULL_PROPOSALS)):
        matches = engine.research(
            chapter,
            store.filter_for_content(terms, chapter),
            current_chapter=100,
            extra_terms=extras,
        )
        content = engine.render(matches)
        root = ET.fromstring(content or "<empty/>")
        excerpts = [t.text for t in root.findall(".//past")]
        print(
            f"chapter 100 {mode}: terms={[item.get('word') for item in root.findall('term')]} duplicated={len(excerpts) - len(set(excerpts))} chars={len(content)}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path",
        type=Path,
        help="Gutenberg plain text or folder with all simplified *_origin.txt files",
    )
    parser.add_argument(
        "--book",
        choices=BOOKS,
        default="journey",
        help="journey #23962, red #24264 or kingdoms #23950",
    )
    parser.add_argument(
        "--semantic",
        action="store_true",
        help="also build a temporary local BGE index and measure combined retrieval",
    )
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--evidence",
        action="store_true",
        help="Print matching excerpts for manual verification",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        if args.path.is_file():
            split_book(args.path, work, book=args.book)
        else:
            for n in range(1, BOOKS[args.book][0] + 1):
                name = f"{n}_origin.txt"
                (work / name).write_bytes((args.path / name).read_bytes())
        print(
            "Chinese source characters",
            sum(len(p.read_text(encoding="utf-8")) for p in work.iterdir()),
        )
        measure(work, book=args.book, verbose=args.verbose, evidence=args.evidence)
        if args.semantic:
            from novelkit import semantic

            semantic.build(work, progress=lambda line: None)
            print("With local semantic retrieval")
            measure(
                work,
                vectors=True,
                book=args.book,
                verbose=args.verbose,
                evidence=args.evidence,
            )


if __name__ == "__main__":
    main()
