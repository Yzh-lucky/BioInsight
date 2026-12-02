from pathlib import Path

import pytest

from scripts.evaluate import (
    build_report,
    evaluate_cases,
    load_cases,
    validate_grounded_citations,
)


def test_load_cases_reads_numbered_acceptance_cases() -> None:
    cases = load_cases(Path("docs/03-evaluation.md"))

    assert len(cases) == 15
    assert cases[0].title == "查询人类 TP53 最新文献。"
    assert cases[-1].title == "用户同时提到多个物种。"


def test_grounded_citation_validation_accepts_tool_ids() -> None:
    validate_grounded_citations(
        "PMID 12345678 uses accession NM_000546.6.",
        allowed_pmids={"12345678"},
        allowed_accessions={"NM_000546.6"},
    )


def test_grounded_citation_validation_rejects_invented_ids() -> None:
    with pytest.raises(AssertionError, match="outside tool results"):
        validate_grounded_citations(
            "PMID 99999999 uses accession NM_999999.1.",
            allowed_pmids={"12345678"},
            allowed_accessions={"NM_000546.6"},
        )


def test_evaluate_cases_produces_success_metrics_and_skips_unsupported() -> None:
    cases = load_cases(Path("docs/03-evaluation.md"))
    results = evaluate_cases(cases)

    assert sum(result.status == "passed" for result in results) == 13
    assert sum(result.status == "skipped" for result in results) == 2
    assert not any(result.status == "failed" for result in results)

    report = build_report(cases, results)
    assert "Success rate: 100.0%" in report
    assert "Average local harness latency:" in report
    assert "Average tokens per executed case:" in report
    assert "| 14 |" in report
    assert "| 15 |" in report