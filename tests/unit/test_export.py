from datetime import date

import pytest

from bioinsight.agent.export import render_bibtex, render_markdown
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import EvidenceRecord, LiteratureArticle, TaskState


def build_task(evidence: list[EvidenceRecord]) -> TaskState:
    return TaskState(
        session_id="session-1",
        task_id="task-export",
        user_intent="TP53 最新文献",
        evidence=evidence,
    )


def article_evidence() -> EvidenceRecord:
    articles = [
        LiteratureArticle(
            pmid="12345678",
            title="TP53 in cholangiocarcinoma",
            journal="Nature",
            publication_date=date(2026, 11, 20),
            doi="10.1000/test",
            abstract="TP53 mutations were frequent.",
            publication_types=["Randomized Controlled Trial"],
            source_url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
        ),
        LiteratureArticle(
            pmid="23456789",
            title="TP53 pathway review",
            journal="J Cancer Res",
            publication_date=date(2025, 1, 1),
        ),
    ]
    return EvidenceRecord(
        step_id="details",
        tool_name="get_article_details",
        source="PubMed",
        data=[article.model_dump(mode="json") for article in articles],
    )


def test_render_markdown_lists_articles_with_metadata() -> None:
    text = render_markdown(build_task([article_evidence()]))

    assert text.startswith("# TP53 最新文献")
    assert "1. TP53 in cholangiocarcinoma" in text
    assert "PMID 12345678" in text
    assert "证据类型：Randomized Controlled Trial" in text
    assert "TP53 mutations were frequent." in text
    assert "文献数量：2" in text


def test_render_bibtex_emits_one_entry_per_article() -> None:
    text = render_bibtex(build_task([article_evidence()]))

    assert "@article{pmid12345678," in text
    assert "@article{pmid23456789," in text
    assert "year = {2026}" in text
    assert "doi = {10.1000/test}" in text
    assert text.count("@article") == 2


def test_export_without_literature_evidence_fails_clearly() -> None:
    with pytest.raises(BioInsightError) as exc_info:
        render_markdown(build_task([]))

    assert exc_info.value.code is ErrorCode.NOT_FOUND
    assert "没有可导出的文献证据" in exc_info.value.message
