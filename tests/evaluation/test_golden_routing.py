"""离线路由评测集：用真实的问答写法校验确定性的识别层。

这里只覆盖不依赖模型和网络的环节（PMID、序号、翻译、重试、序列类型），
用来在 CI 里守住「同一问题的不同说法被一致识别」这条底线。
"""

import json
from pathlib import Path
from typing import Any

import pytest

from bioinsight.agent.identifiers import (
    extract_pmid,
    extract_sequence_type,
    is_retry_request,
    is_translation_request,
    parse_article_index,
)

_CASES: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "golden_questions.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_golden_question_routing(case: dict[str, Any]) -> None:
    question = case["question"]
    expect = case["expect"]
    actual: dict[str, Any] = {}
    expected: dict[str, Any] = {}

    if "pmid" in expect:
        expected["pmid"] = expect["pmid"]
        actual["pmid"] = extract_pmid(question)
    if "article_index" in expect:
        expected["article_index"] = expect["article_index"]
        actual["article_index"] = parse_article_index(question)
    if "translation" in expect:
        expected["translation"] = expect["translation"]
        actual["translation"] = is_translation_request(question)
    if "retry" in expect:
        expected["retry"] = expect["retry"]
        actual["retry"] = is_retry_request(question)
    if "sequence_type" in expect:
        expected["sequence_type"] = expect["sequence_type"]
        sequence_type = extract_sequence_type(question)
        actual["sequence_type"] = sequence_type.value if sequence_type else None

    assert actual == expected
