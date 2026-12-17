"""把一轮任务里的文献证据导出成 Markdown 或 BibTeX。

导出的内容只来自已经落库的证据，不重新访问 PubMed，也不接受模型生成内容，
因此导出的条目和界面上看到的引用完全一致。
"""

from typing import Any

from pydantic import ValidationError

from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import LiteratureArticle, TaskState


def _literature_articles(task: TaskState) -> list[LiteratureArticle]:
    articles: list[LiteratureArticle] = []
    seen: set[str] = set()
    for record in task.evidence:
        if record.tool_name != "get_article_details":
            continue
        payload: Any = record.data
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            try:
                article = LiteratureArticle.model_validate(item)
            except ValidationError:
                continue
            if article.pmid in seen:
                continue
            seen.add(article.pmid)
            articles.append(article)
    if not articles:
        raise BioInsightError(
            ErrorCode.NOT_FOUND,
            "本轮没有可导出的文献证据",
            details={"hint": "先检索文献再导出"},
        )
    return articles


def _meta_line(article: LiteratureArticle) -> str:
    parts = [article.journal]
    if article.publication_date is not None:
        parts.append(article.publication_date.isoformat())
    parts.append(f"PMID {article.pmid}")
    if article.doi:
        parts.append(f"DOI {article.doi}")
    return " · ".join(part for part in parts if part)


def render_markdown(task: TaskState) -> str:
    articles = _literature_articles(task)
    lines = [
        f"# {task.user_intent}",
        "",
        f"- 任务 ID：{task.task_id}",
        f"- 会话 ID：{task.session_id}",
        f"- 文献数量：{len(articles)}",
        "",
    ]
    for index, article in enumerate(articles, start=1):
        lines.append(f"## {index}. {article.title}")
        lines.append("")
        lines.append(f"_{_meta_line(article)}_")
        if article.publication_types:
            lines.append("")
            lines.append(f"证据类型：{'、'.join(article.publication_types)}")
        if article.abstract:
            lines.append("")
            lines.append(article.abstract)
        if article.source_url:
            lines.append("")
            lines.append(article.source_url)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _bibtex_escape(value: str) -> str:
    return value.replace("{", "").replace("}", "").replace("\\", "")


def render_bibtex(task: TaskState) -> str:
    articles = _literature_articles(task)
    entries: list[str] = []
    for article in articles:
        year = str(article.publication_date.year) if article.publication_date else "n.d."
        fields = [
            ("title", article.title),
            ("journal", article.journal),
            ("year", year),
            ("doi", article.doi),
            ("pmid", article.pmid),
        ]
        body = ",\n".join(
            f"  {name} = {{{_bibtex_escape(value)}}}"
            for name, value in fields
            if value
        )
        entries.append(f"@article{{pmid{article.pmid},\n{body}\n}}")
    return "\n\n".join(entries) + "\n"


__all__ = ["render_bibtex", "render_markdown"]
