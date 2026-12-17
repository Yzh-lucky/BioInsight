import pytest

from bioinsight.agent.identifiers import (
    extract_pmid,
    extract_sequence_type,
    is_retry_request,
    is_translation_request,
    parse_article_index,
)
from bioinsight.domain.enums import SequenceType


@pytest.mark.parametrize(
    "text",
    [
        "PMID 42196600的文献摘要是什么",
        "PMID：42196600 的摘要",
        "PMID:42196600",
        "PMID为42196600的文献摘要翻译成中文",
        "PMID是42196600",
        "PMID号42196600",
        "把 PMID 为 42196600 的文献摘要翻译成中文",
    ],
)
def test_prefixed_pmid_variants(text: str) -> None:
    assert extract_pmid(text) == "42196600"


@pytest.mark.parametrize(
    "text",
    [
        "42196600 这篇文献的摘要翻译成中文",
        "帮我翻译 42196600 这篇文章",
        "abstract of 42196600",
    ],
)
def test_bare_pmid_needs_literature_context(text: str) -> None:
    assert extract_pmid(text) == "42196600"


@pytest.mark.parametrize(
    "text",
    [
        "2026 年发表的文献有哪些",
        "NM_000546.6 长度为 2512 bp",
        "查询人类 TP53 的最新文献",
        "",
    ],
)
def test_numbers_that_are_not_pmids(text: str) -> None:
    assert extract_pmid(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("第一篇的摘要", 0),
        ("第1篇的摘要", 0),
        ("第 3 条讲什么", 2),
        ("第十一篇", 10),
        ("第12篇", 11),
        ("第二十三条", 22),
        ("最后一篇", -1),
        ("末篇的结论", -1),
        ("倒数第二篇", -2),
        ("倒数第 3 篇", -3),
        ("帮我找文献", None),
        ("第十一周的安排", None),
    ],
)
def test_article_index_variants(text: str, expected: int | None) -> None:
    assert parse_article_index(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("获取标准转录本序列", SequenceType.CDNA),
        ("要 mRNA 序列", SequenceType.CDNA),
        ("cDNA 版本", SequenceType.CDNA),
        ("编码序列", SequenceType.CDNA),
        ("开放阅读框", SequenceType.CDNA),
        ("transcript sequence", SequenceType.CDNA),
        ("基因组序列", SequenceType.GENOMIC),
        ("gDNA 版本", SequenceType.GENOMIC),
        ("genomic sequence", SequenceType.GENOMIC),
        ("蛋白序列", SequenceType.PROTEIN),
        ("氨基酸序列", SequenceType.PROTEIN),
        ("protein sequence", SequenceType.PROTEIN),
        ("查询人类 TP53 的最新文献", None),
    ],
)
def test_sequence_type_synonyms(text: str, expected: SequenceType | None) -> None:
    assert extract_sequence_type(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "翻译这篇文章的摘要",
        "把摘要翻译成中文",
        "把摘要译成中文",
        "把摘要写成中文",
        "translate the abstract",
        "摘要的中文版本",
    ],
)
def test_translation_variants(text: str) -> None:
    assert is_translation_request(text) is True


@pytest.mark.parametrize("text", ["这篇文献讲了什么", "查询 TP53 序列"])
def test_not_translation_requests(text: str) -> None:
    assert is_translation_request(text) is False


@pytest.mark.parametrize(
    "text",
    ["重试一下", "再试一次", "重新跑一遍", "重跑", "再执行一遍", "retry", "try again"],
)
def test_retry_variants(text: str) -> None:
    assert is_retry_request(text) is True


@pytest.mark.parametrize("text", ["再查一下 BRCA1", "查询小鼠 Trp53"])
def test_not_retry_requests(text: str) -> None:
    assert is_retry_request(text) is False
