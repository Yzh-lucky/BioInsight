from datetime import UTC, datetime

from streamlit.testing.v1 import AppTest

from bioinsight.agent.answers import AnswerCitation
from bioinsight.agent.state import EvidenceItem
from bioinsight.api.schemas import (
    HealthResponse,
    MessageResponse,
    SessionCreateResponse,
    TaskTraceResponse,
)
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import LiteratureArticle, SequenceArtifact
from bioinsight.ui.streamlit_app import APIRequestError

RETRIEVED_AT = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


class FakeStreamlitClient:
    def __init__(self) -> None:
        self.sessions_created = 0
        self.messages_sent = 0
        self.trace_calls = 0
        self.download_calls = 0

    def health(self) -> HealthResponse:
        return HealthResponse(status="ok", environment="test")

    def create_session(self) -> str:
        self.sessions_created += 1
        return SessionCreateResponse(session_id=f"session-{self.sessions_created}").session_id

    def send_message(self, session_id: str, message: str) -> MessageResponse:
        del session_id
        self.messages_sent += 1
        article = LiteratureArticle(
            pmid="12345678",
            title="TP53 suppresses tumor growth",
            journal="Cancer Research",
            doi="10.1000/tp53.2026",
            abstract="TP53 activates cell-cycle arrest and apoptosis.",
            source_url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
        )
        artifact = SequenceArtifact(
            accession="NM_000546.6",
            species="human",
            length=2512,
            artifact_path="/srv/bioinsight/data/artifacts/sequences/NM_000546.6.fasta",
            source_url="https://example.test/NM_000546.6",
            checksum="sha256:" + "a" * 64,
            retrieved_at=RETRIEVED_AT,
        )
        return MessageResponse(
            session_id="session-1",
            task_id="task-ui",
            status=TaskStatus.COMPLETED,
            answer="TP53 文献与序列结果如下。[1] [2]",
            answer_status="complete",
            citations=[
                AnswerCitation(
                    key="E1",
                    kind="evidence",
                    identifier=article.pmid,
                    source="PubMed",
                    retrieved_at=RETRIEVED_AT,
                    pmid=article.pmid,
                    doi=article.doi,
                    source_url=article.source_url,
                ),
                AnswerCitation(
                    key="A1",
                    kind="artifact",
                    identifier=artifact.accession,
                    source="NCBI",
                    retrieved_at=artifact.retrieved_at,
                    accession=artifact.accession,
                    source_url=artifact.source_url,
                    length=artifact.length,
                    species=artifact.species,
                    sequence_type=artifact.sequence_type.value,
                ),
            ],
            evidence=[
                EvidenceItem(
                    step_id="article-step",
                    tool_name="get_article_details",
                    source="PubMed",
                    data=article,
                )
            ],
            artifacts=[artifact],
            errors=[],
        )

    def download_artifact(self, artifact_id: str) -> bytes:
        assert artifact_id == "sequences/NM_000546.6.fasta"
        return b">NM_000546.6\nACGT\n"

    def get_trace(self, task_id: str) -> TaskTraceResponse:
        assert task_id == "task-ui"
        self.trace_calls += 1
        return TaskTraceResponse(
            task_id=task_id,
            status=TaskStatus.COMPLETED,
            steps=[],
            tool_calls=[],
            llm_usage=[],
            messages=[],
        )


class FailingMessageClient(FakeStreamlitClient):
    def send_message(self, session_id: str, message: str) -> MessageResponse:
        del session_id, message
        raise APIRequestError(
            code="TIMEOUT",
            message="API request timed out",
            status_code=504,
            retryable=True,
        )


class AmbiguousReferenceClient(FakeStreamlitClient):
    def send_message(self, session_id: str, message: str) -> MessageResponse:
        del message
        self.messages_sent += 1
        return MessageResponse(
            session_id=session_id,
            task_id="task-ambiguous",
            status=TaskStatus.WAITING_FOR_CLARIFICATION,
            answer=None,
            answer_status=None,
            clarification_needed="上一轮有多个候选文献，请明确是哪一篇或提供 PMID。",
        )


def streamlit_script(client: FakeStreamlitClient) -> None:
    from bioinsight.ui.streamlit_app import main

    main(client)  # type: ignore[arg-type]


def test_streamlit_app_smoke_flow() -> None:
    client = FakeStreamlitClient()
    app = AppTest.from_function(
        streamlit_script,
        default_timeout=10,
        kwargs={"client": client},
    ).run()

    assert not app.exception
    assert app.title[0].value == "🧬 BioInsight"
    assert app.chat_input[0].placeholder.startswith("例如")
    assert client.sessions_created == 1

    new_session_button = next(item for item in app.button if item.label == "新建会话")
    new_session_button.click().run()
    assert not app.exception
    assert client.sessions_created == 2

    app.chat_input[0].set_value("查询 TP53 文献和序列").run()

    assert not app.exception
    assert client.messages_sent == 1
    assert any("TP53 文献与序列结果如下" in item.value for item in app.markdown)
    assert any("PMID: 12345678" in item.value for item in app.caption)
    assert any("DOI: 10.1000/tp53.2026" in item.value for item in app.caption)
    assert any("NM_000546.6" in item.value for item in app.markdown)
    assert len(app.download_button) == 1
    assert app.download_button[0].label == "下载 FASTA"
    assert any("调试 Trace（默认折叠）" in item.label for item in app.expander)

    trace_button = next(item for item in app.button if item.label == "加载 / 刷新 Trace")
    trace_button.click().run()

    assert not app.exception
    assert client.trace_calls == 1
    assert len(app.json) == 1
def test_streamlit_app_displays_api_errors_without_traceback() -> None:
    client = FailingMessageClient()
    app = AppTest.from_function(
        streamlit_script,
        default_timeout=10,
        kwargs={"client": client},
    ).run()

    app.chat_input[0].set_value("触发超时").run()

    assert not app.exception
    assert any("TIMEOUT" in item.value for item in app.error)
    assert any("API request timed out" in item.value for item in app.error)
def test_streamlit_app_displays_clarification_question() -> None:
    client = AmbiguousReferenceClient()
    app = AppTest.from_function(
        streamlit_script,
        default_timeout=10,
        kwargs={"client": client},
    ).run()

    app.chat_input[0].set_value("刚才那篇讲了什么？").run()

    assert not app.exception
    assert any("请明确是哪一篇" in item.value for item in app.warning)