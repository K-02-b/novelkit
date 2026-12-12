"""Query-local ranking features for Chinese passages, independent of any particular novel."""

from __future__ import annotations

import re

from .signals import cosine

# Match a question / allusion with the kind of evidence that can resolve it.
# A title is often described using different words than the character uses later.
_RELATIONS = (
    (
        r"题字|诗句|石碑|碑文|上联|下联|石碣|牌匾|题词|铭文|字迹|刻字|信中",
        r"刻[在有着著]|一行字|大字|小字|题[着著字]|碑文|写[有着著]|石碑|匾额|石碣",
    ),
    (
        r"家人|父亲|父王|母亲|父母|兄弟|姐妹|儿女|亲人|家世|身世|亲生|爹娘|血缘",
        r"之子|之女|父[王亲子]|母[亲女]|妻[子儿]?|兄长|妹妹|哥哥|姐姐|儿子|女儿|爹娘|所生|亲生|养的",
    ),
    (
        r"父亲|父王|生父|家父|父母|老爸|爸爸|爹",
        r"父[王亲]|(?:生|家|亲|其)父|老爸|爸爸|爹|之[子女]",
    ),
    (
        r"母亲|母后|生母|父母|妈妈|娘亲",
        r"母[后亲]|(?:生|亲|其)母|妈妈|娘亲|所生",
    ),
    (
        r"夫人|太太|媳妇|配偶|丈夫|妻子|结婚|成亲|出嫁|夫君|未婚|相公",
        r"娶|嫁|成亲|成婚|结婚|联姻|婚约|夫[妻人君妇]|妻[子室]|丈夫|相公|配偶|媳妇",
    ),
    (
        r"孩子|儿子|女儿|子女|亲子|长子|独子|千金",
        r"子女|儿女|所生|生[了有下]|儿子|女儿|之[子女]|长子|独子|嫡[子女]|千金",
    ),
    (
        r"地处|故乡|何处|哪里|在哪|哪一国|家乡|故国|国度|何方|祖籍|所在",
        r"境内|国界|属于|隶属|国[内中境]|[州洲国]的?|地界|祖居|座落|坐落|位于|地处|老家|故乡|来自",
    ),
    (
        r"住处|洞府|府邸|住址|道观|住在|家在|寓所|居所|宅子|家门",
        r"住[在了进到]|家住|居住|现居|居[于在]|搬[入进到]|宅邸|府邸|仙宫|住所|洞府|住宅|寓所|道场|老家",
    ),
    (
        r"曾经|当差|官职|差事|品级|官威|职位|职务|当年|从前|任职|早先|原先",
        r"曾[为任做是]|原[是为]|官职|封[为了他我]|职[位责务]|品[级阶]|将军|元帅|大臣|侍卫|掌管|镇守|任职|担任|[大小]将|[有无]品|入流",
    ),
    (
        r"名字|叫[什甚]|原名|本名|法名|[别旧新]称|称呼|[别名称]号|绰号|别名|称作|另一个名",
        r"起名|取名|改[叫名]|名[曰为叫]|唤作|唤做|又[唤名称]|又叫(?![住来去])|叫[做作]|别名|称[为作]|法名|小名|乳名|原名|本名|绰号|别号",
    ),
    (
        r"原名|本名|曾用名|原[叫姓]|(?:原先|以前|从前|小时候).{0,8}(?:名字|姓|叫)",
        r"本[名姓]|原[名姓]|曾用名|[乳小]名|旧名|原[来先]?叫|原本[是叫]",
    ),
    (
        r"原形|真身|本相|真面目|来历|身份|本体|身世|前身|究竟是谁",
        r"原来是|原[为是]|本[是体相]|真身|原形|所化|化[作身成]|变[作成]|出身|原名|其实是",
    ),
    (
        r"谁的|主人|物归|拥有|所有者|所属|归谁|归还|收回",
        r"所有|原属|归[我他她]|主[人子]|[你我他她]的|掌管|归还|还[我他她]|所有者|之[物处]",
    ),
    (
        r"用处|功用|为何|用途|使用|用来|怎么用|作用|能做|做什么",
        r"能[够把将使令]|用于|可以|用来|之用|可[用以]|专[门为治]|使[用得]|功效",
    ),
    (
        r"多久|多少年|何时|多长时间|每年|几天|频率|日子|周岁|岁数|年龄|等到|日期|多大",
        r"[零〇一二两三四五六七八九十百千万半\d]+[个余多]?[年岁天日月时分秒]|每[年天月日]",
    ),
    (
        r"分量|重量|多重|多高|多长|多宽|多远|多少钱|价钱|价值|几斤|距离|尺寸|宽度|长度",
        r"[零〇一二两三四五六七八九十百千万亿半\d]+[余多]?[斤两里米尺寸丈公里元块钱银金]|重达|长达",
    ),
    (
        r"送|给[我他她]|赠|传授|传人|交给|托付|师承|拜师|恩人",
        r"赐[予给我了]|送[了给他她我]|赠[予与送]|交给|传[给授]|递给|托付|收[了作]|师父|徒弟",
    ),
    (
        r"拿走|偷|偷走|丢失|找回|夺回|丢了|失去|遗失",
        r"偷|丢|窃|抢|夺|拿[走去]|盗|失踪|取回|遗失|归还",
    ),
)
_RELATIONS = tuple((re.compile(q), re.compile(a)) for q, a in _RELATIONS)
_INTRO = re.compile(
    r"名[为曰叫]|唤[为作做]|号[为曰称叫]|改名|[又本原]名|[人都]叫|原[是为]|本[是为]|乃[是我]|也就是|指的是|称[为作]|所谓"
)
PERSON = re.compile(
    r"她|他[是叫的]|[叫称喊唤]他|儿子|女儿|姐姐|妹妹|兄长|夫人|姑娘|少年|少女|自称|本名|真名|父亲|母亲|姓[氏名]|绰号"
)
_END = re.compile(r"[。！？!?；;\n]+[」』”’]*")
_ANAPHORA = re.compile(
    r"此[人地物事]|这[人位名个件]|那[人位名个件]|[她他它]的|[她他它]是"
)


def intentions(phrases):
    return [evidence for q, evidence in _RELATIONS if q.search(phrases)]


def _expand(raw, start, end, width):
    """Bound a dialogue turn on both sides. Keep the sentence containing the match."""
    radius = min(140, width)
    lo = max(0, start - radius)
    hi = min(len(raw), end + radius)
    left = _END.search(raw, lo, start) if lo else None
    if left and start - left.end() >= radius // 2:
        lo = left.end()
    if hi < len(raw):
        right = list(_END.finditer(raw, end, hi))
        if right and right[-1].end() - end >= radius // 2:
            hi = right[-1].end()
    return (
        ("…" if lo else "")
        + re.sub(r"\s+", " ", raw[lo:hi]).strip()
        + ("…" if hi < len(raw) else "")
    )


def candidate(
    raw,
    position,
    term,
    center,
    queries,
    features,
    clues,
    width,
    *,
    first=False,
    person=False,
):
    """Return relevance and the evidence window. Never rank on text that was discarded."""
    direct = center.strip("… ")
    clean = direct.replace(term, "")
    before, _, after = direct.partition(term)
    defines = bool(
        _INTRO.search(before[-9:])
        or re.match(
            r"[」』”]*[，,]?(?:是|即|乃|为|原是|本是|又名|又叫|[重长高宽]达?)", after
        )
    )
    direct_hits = sum(bool(p.search(clean)) for p in queries)
    linked = 0
    excerpt = center
    question = direct.rstrip("」』”").endswith(("?", "？"))
    # Expand selectively. A short reply, a question or a name alone often omits the
    # speaker or the fact being defined. Extra text may not come from another chapter.
    if width > 0 and (queries or person or question or len(direct) <= 32):
        expanded = _expand(raw, position, position + len(term), width)
        nearby = expanded.replace(term, "")
        linked = max(0, sum(bool(p.search(nearby)) for p in queries) - direct_hits)
        if (
            linked
            or person
            or (question and len(direct) <= 48)
            or (len(direct) <= 32 and (defines or _ANAPHORA.search(direct) or first))
        ):
            excerpt = expanded
    overlap = features(direct, term) if clues else set()
    score = 8 * direct_hits + 4 * linked + 6 * defines + 1.5 * first
    score += min(5, len(clues & overlap) * 1.5) + 5 * cosine(clues, overlap)
    if person and PERSON.search(direct):
        score += 5
    if direct_hits and question and not linked:
        score -= 2
    return score, excerpt
