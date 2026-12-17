import re

from bioinsight.domain.enums import SequenceType

# 「PMID 42196600」「PMID：42196600」「PMID为42196600」「PMID号42196600」等写法等价
_PMID_PATTERN = re.compile(
    r"PMID\s*(?:为|是|号|编号|[:：#])?\s*(\d{4,9})",
    re.IGNORECASE,
)
_BARE_PMID_PATTERN = re.compile(r"(?<![\d.])(\d{7,9})(?![\d.])")
_LITERATURE_HINT_PATTERN = re.compile(
    r"文献|文章|摘要|论文|paper|article|abstract|这(?:篇|个|条)|那(?:篇|个|条)",
    re.IGNORECASE,
)

_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
# 第1篇 / 第一篇 / 第十一篇 / 第二十三篇 / 第 12 条
_ORDINAL_PATTERN = re.compile(
    # 「第一个基因」这类指代不是文献序号，用负向断言排除
    r"第\s*([一二三四五六七八九十两]+|\d+)\s*(?:篇|条|项|个(?!基因|序列|物种|问题|选项|指标))"
)
_LAST_ARTICLE_PATTERN = re.compile(
    r"(?:最后|末)\s*一?\s*(?:篇|条|个(?!基因|序列|物种|问题|选项|指标))"
)
_FROM_END_PATTERN = re.compile(
    r"倒数\s*第?\s*([一二三四五六七八九十两]+|\d+)\s*(?:篇|条|个(?!基因|序列|物种|问题|选项|指标))"
)

_TRANSLATION_PATTERN = re.compile(
    r"(?:翻译|译成|译为|translate|translation).{0,30}(?:摘要|abstract)|"
    r"(?:摘要|abstract).{0,30}(?:翻译|译成|译为|中文|translate)",
    re.IGNORECASE,
)
_RETRY_PATTERN = re.compile(
    r"重试|再试|再来一次|重新执行|重新跑|重跑|再执行一遍|再跑一遍|retry|try again|again",
    re.IGNORECASE,
)

_SEQUENCE_TYPE_RULES: tuple[tuple[re.Pattern[str], SequenceType], ...] = (
    (
        re.compile(r"基因组|gDNA|genomic|genome", re.IGNORECASE),
        SequenceType.GENOMIC,
    ),
    (
        re.compile(r"蛋白|氨基酸|protein|peptide|amino\s*acid", re.IGNORECASE),
        SequenceType.PROTEIN,
    ),
    (
        re.compile(
            r"转录本|转录产物|信使RNA|mRNA|cDNA|CDS|编码序列|开放阅读框|ORF|transcript",
            re.IGNORECASE,
        ),
        SequenceType.CDNA,
    ),
)


def extract_pmid(text: str) -> str | None:
    """从用户输入中取出显式 PMID。

    优先识别带 PMID 前缀的写法；没有前缀时，只有在句子里提到文献/摘要等
    关键词的情况下，才把一个独立的 7-9 位数字当作 PMID，避免误伤年份、
    长度等普通数字。
    """

    prefixed = _PMID_PATTERN.search(text)
    if prefixed is not None:
        return prefixed.group(1)
    if _LITERATURE_HINT_PATTERN.search(text) is None:
        return None
    bare = _BARE_PMID_PATTERN.search(text)
    return bare.group(1) if bare is not None else None


def parse_article_index(text: str) -> int | None:
    """把「第 N 篇 / 最后一篇 / 倒数第二篇」解析成序号。

    非负数为 0-based 正序；负数按「末位倒数」编码：-1 表示最后一篇，
    -2 表示倒数第二篇，调用方用 ``len(items) + value`` 还原。
    """

    from_end = _FROM_END_PATTERN.search(text)
    if from_end is not None:
        value = _to_int(from_end.group(1))
        return -value if value is not None and value > 0 else None

    if _LAST_ARTICLE_PATTERN.search(text) is not None:
        return -1

    ordinal = _ORDINAL_PATTERN.search(text)
    if ordinal is None:
        return None
    value = _to_int(ordinal.group(1))
    return value - 1 if value is not None and value > 0 else None


def is_translation_request(text: str) -> bool:
    return _TRANSLATION_PATTERN.search(text) is not None


def is_retry_request(text: str) -> bool:
    return _RETRY_PATTERN.search(text) is not None


def extract_sequence_type(text: str) -> SequenceType | None:
    """从原文里判断序列类型；比模型抽取更确定，用于纠正漏抽或抽错。"""

    for pattern, sequence_type in _SEQUENCE_TYPE_RULES:
        if pattern.search(text):
            return sequence_type
    return None


def _to_int(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    return _cn_to_int(token)


def _cn_to_int(token: str) -> int | None:
    if not token:
        return None
    if "十" not in token:
        value = 0
        for char in token:
            digit = _CN_DIGITS.get(char)
            if digit is None:
                return None
            value = value * 10 + digit
        return value
    tens, _, ones = token.partition("十")
    if tens and tens not in _CN_DIGITS:
        return None
    if ones and ones not in _CN_DIGITS:
        return None
    tens_value = _CN_DIGITS[tens] if tens else 1
    ones_value = _CN_DIGITS[ones] if ones else 0
    return tens_value * 10 + ones_value
