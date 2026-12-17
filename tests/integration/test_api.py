from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.answers import AnswerCitation, ComposedAnswer
from bioinsight.agent.state import EvidenceItem, RuntimeIssue, TaskRunResult
from bioinsight.api.app import AppServices, create_app
from bioinsight.config import Settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import (
    EvidenceRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
)
from bioinsight.storage.artifacts import ArtifactStore
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import (
    SessionArtifactRepository,
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
    UsageRepository,
)

RETRIEVED_AT = datetime(2026, 11, 30, 10, 15, tzinfo=UTC)


class FakeRuntime:
    def __init__(
        self,
        *,
        session_repository: SessionRepository,
        task_repository: TaskRepository,
        tool_call_repository: ToolCallRepository,
        usage_repository: UsageRepository,
        article: LiteratureArticle,
        artifact: SequenceArtifact,
    ) -> None:
        self.session_repository = session_repository
        self.task_repository = task_repository
        self.tool_call_repository = tool_call_repository
        self.usage_repository = usage_repository
        self.article = article
        self.artifact = artifact

    async def run_turn(
        self,
        *,
        session_id: str,
        task_id: str,
        user_message: str,
        trace_id: str | None = None,
        on_event: Any = None,
    ) -> TaskRunResult:
        del trace_id
        if on_event is not None:
            await on_event(
                {
                    "type": "step_started",
                    "step_id": "article-step",
                    "tool_name": "get_article_details",
                    "description": "Fetch article details",
                }
            )
        if user_message == "explode":
            raise BioInsightError(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "agent dependency failed",
                details={"dependency": "deepseek"},
            )
        self.session_repository.add_message(
            session_id=session_id,
            role="user",
            content=user_message,
            task_id=task_id,
        )
        if user_message == "tool-fail":
            self.task_repository.save(
                TaskState(
                    session_id=session_id,
                    task_id=task_id,
                    user_intent=user_message,
                    step_count=1,
                    status=TaskStatus.FAILED,
                )
            )
            return TaskRunResult(
                task_id=task_id,
                status=TaskStatus.FAILED,
                errors=[
                    RuntimeIssue(
                        code=ErrorCode.TIMEOUT,
                        message="PubMed request timed out",
                        retryable=True,
                    )
                ],
                steps_executed=1,
            )
        evidence = EvidenceRecord(
            step_id="article-step",
            tool_name="get_article_details",
            source="PubMed",
            data=self.article.model_dump(mode="json"),
            retrieved_at=RETRIEVED_AT,
        )
        state = TaskState(
            session_id=session_id,
            task_id=task_id,
            user_intent=user_message,
            active_gene="TP53",
            species="human",
            pmids=[self.article.pmid],
            selected_pmid=self.article.pmid,
            artifacts=[self.artifact],
            evidence=[evidence],
            step_count=2,
            status=TaskStatus.COMPLETED,
        )
        self.task_repository.save(state)
        self.tool_call_repository.create(
            task_id=task_id,
            trace_id="trace-api",
            tool_name="get_article_details",
            tool_input={"pmids": [self.article.pmid]},
            tool_output_summary={"count": 1},
            status="success",
            latency_ms=12.5,
        )
        self.usage_repository.create(
            task_id=task_id,
            model_name="deepseek-v4-flash",
            prompt_tokens=30,
            completion_tokens=10,
            request_id="request-api",
        )
        return TaskRunResult(
            task_id=task_id,
            status=TaskStatus.COMPLETED,
            evidence=[
                EvidenceItem(
                    step_id="article-step",
                    tool_name="get_article_details",
                    source="PubMed",
                    data=self.article,
                )
            ],
            artifacts=[self.artifact],
            steps_executed=2,
        )


class FakeComposer:
    def __init__(self, article: LiteratureArticle, artifact: SequenceArtifact) -> None:
        self.article = article
        self.artifact = artifact
        self.calls = 0

    async def compose(
        self,
        *,
        task_id: str,
        user_request: str,
        evidence: Sequence[EvidenceRecord],
        artifacts: Sequence[SequenceArtifact],
        errors: Sequence[RuntimeIssue] = (),
    ) -> ComposedAnswer:
        del evidence
        self.calls += 1
        if user_request == "compose-fail":
            raise BioInsightError(ErrorCode.UPSTREAM_UNAVAILABLE, "answer composer is offline")
        if errors:
            return ComposedAnswer(
                task_id=task_id,
                status="failed",
                text="无法生成回答：PubMed request timed out",
                notes=[error.message for error in errors],
            )
        assert artifacts == [self.artifact]
        citations = [
            AnswerCitation(
                key="E1",
                kind="evidence",
                identifier=self.article.pmid,
                source="PubMed",
                retrieved_at=RETRIEVED_AT,
                pmid=self.article.pmid,
                doi=self.article.doi,
                source_url=self.article.source_url,
            ),
            AnswerCitation(
                key="A1",
                kind="artifact",
                identifier=self.artifact.accession,
                source="NCBI",
                retrieved_at=self.artifact.retrieved_at,
                accession=self.artifact.accession,
                source_url=self.artifact.source_url,
                length=self.artifact.length,
                species=self.artifact.species,
                sequence_type=self.artifact.sequence_type.value,
            ),
        ]
        return ComposedAnswer(
            task_id=task_id,
            status="complete",
            text=(
                "TP53 结果已整理。[1] 序列 NM_000546.6 已保存。[2]\n\n"
                "参考来源：PMID 12345678；Accession NM_000546.6"
            ),
            citations=citations,
        )


@pytest.fixture
def api_client(tmp_path: Path) -> Iterator[TestClient]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    artifact_store.save_bytes("sequences/NM_000546.6.fasta", b">NM_000546.6\nACGT\n")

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
        artifact_path=artifact_store.root / "sequences" / "NM_000546.6.fasta",
        source_url="https://example.test/NM_000546.6",
        checksum="sha256:" + "a" * 64,
        retrieved_at=RETRIEVED_AT,
    )
    session_repository = SessionRepository(session_factory)
    task_repository = TaskRepository(session_factory)
    tool_call_repository = ToolCallRepository(session_factory)
    usage_repository = UsageRepository(session_factory)
    artifact_repository = SessionArtifactRepository(session_factory)
    runtime = FakeRuntime(
        session_repository=session_repository,
        task_repository=task_repository,
        tool_call_repository=tool_call_repository,
        usage_repository=usage_repository,
        article=article,
        artifact=artifact,
    )
    composer = FakeComposer(article, artifact)
    settings = Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="secret-api-key",
        ncbi_email="developer@example.com",
    )
    services = AppServices(
        settings=settings,
        runtime=runtime,  # type: ignore[arg-type]
        answer_composer=composer,  # type: ignore[arg-type]
        session_repository=session_repository,
        task_repository=task_repository,
        tool_call_repository=tool_call_repository,
        usage_repository=usage_repository,
        artifact_repository=artifact_repository,
        artifact_store=artifact_store,
        session_factory=session_factory,
    )
    app = create_app(services)
    with TestClient(app) as client:
        yield client
    engine.dispose()


def create_session(client: TestClient) -> str:
    response = client.post("/sessions")
    assert response.status_code == 201
    return response.json()["session_id"]


def send_message(client: TestClient, session_id: str, message: str = "查询 TP53") -> dict[str, Any]:
    response = client.post(
        f"/sessions/{session_id}/messages",
        json={"message": message},
    )
    assert response.status_code == 200
    return response.json()


def test_desktop_ui_is_served(api_client: TestClient) -> None:
    redirect = api_client.get("/", follow_redirects=False)
    assert redirect.status_code in {302, 307}
    assert redirect.headers["location"] == "/app/"

    page = api_client.get("/app/")
    assert page.status_code == 200
    assert "BioInsight 桌面工作台" in page.text
    assert "sessionHistory" in page.text
    assert "历史会话" in page.text
    assert "app.js" in page.text

    script = api_client.get("/app/app.js")
    assert script.status_code == 200
    assert "sendPrompt" in script.text
    assert "loadSessions" in script.text
    assert "openSession" in script.text
    assert "renderSessionHistory" in script.text
    assert "historyPayloadFromTask" in script.text
    assert "deleteSession" in script.text
    assert "data-delete-session-id" in script.text
    assert "history-more" in script.text
    assert "deleteConfirmModal" in page.text
    assert "openDeleteConfirm" in script.text
    assert "confirmDeleteSession" in script.text


def test_use_cases_page_is_served(api_client: TestClient) -> None:
    page = api_client.get("/app/use-cases.html")
    assert page.status_code == 200
    assert "使用案例" in page.text
    assert "返回工作台" in page.text

    index = api_client.get("/app/")
    assert 'href="use-cases.html"' in index.text


def test_health_endpoint(api_client: TestClient) -> None:
    response = api_client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "environment": "development"}


def test_session_message_and_task_endpoints(api_client: TestClient) -> None:
    session_id = create_session(api_client)

    message_response = send_message(api_client, session_id)

    assert message_response["session_id"] == session_id
    assert message_response["status"] == "completed"
    assert message_response["answer_status"] == "complete"
    assert "PMID 12345678" in message_response["answer"]
    assert "NM_000546.6" in message_response["answer"]
    assert message_response["errors"] == []
    task_id = message_response["task_id"]

    task_response = api_client.get(f"/tasks/{task_id}")
    assert task_response.status_code == 200
    task = task_response.json()
    assert task["task_id"] == task_id
    assert task["status"] == "completed"
    assert task["active_gene"] == "TP53"
    assert task["pmids"] == ["12345678"]
    assert task["artifacts"][0]["accession"] == "NM_000546.6"


def test_task_trace_endpoint(api_client: TestClient) -> None:
    session_id = create_session(api_client)
    task_id = send_message(api_client, session_id)["task_id"]

    response = api_client.get(f"/tasks/{task_id}/trace")

    assert response.status_code == 200
    trace = response.json()
    assert trace["task_id"] == task_id
    assert trace["steps"] == []
    assert trace["tool_calls"][0]["tool_name"] == "get_article_details"
    assert trace["tool_calls"][0]["trace_id"] == "trace-api"
    assert trace["llm_usage"][0]["total_tokens"] == 40
    assert trace["messages"][0]["role"] == "user"


def test_artifact_download(api_client: TestClient) -> None:
    response = api_client.get("/artifacts/sequences/NM_000546.6.fasta")

    assert response.status_code == 200
    assert response.content == b">NM_000546.6\nACGT\n"
    assert "NM_000546.6.fasta" in response.headers["content-disposition"]


def test_unknown_session_returns_unified_error(api_client: TestClient) -> None:
    response = api_client.post(
        "/sessions/missing-session/messages",
        json={"message": "查询 TP53"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    assert "missing-session" in response.json()["error"]["message"]


def test_agent_exception_returns_unified_error(api_client: TestClient) -> None:
    session_id = create_session(api_client)

    response = api_client.post(
        f"/sessions/{session_id}/messages",
        json={"message": "explode"},
    )

    assert response.status_code == 503
    assert response.json()["error"] == {
        "code": "UPSTREAM_UNAVAILABLE",
        "message": "agent dependency failed",
        "retryable": True,
        "details": {"dependency": "deepseek"},
        "suggestions": [],
    }


def test_runtime_tool_failure_uses_unified_error_items(api_client: TestClient) -> None:
    session_id = create_session(api_client)

    response = api_client.post(
        f"/sessions/{session_id}/messages",
        json={"message": "tool-fail"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "failed"
    assert payload["answer_status"] == "failed"
    assert payload["errors"] == [
        {
            "code": "TIMEOUT",
            "message": "PubMed request timed out",
            "retryable": True,
            "details": {},
            "suggestions": [],
        }
    ]
    assert "PubMed request timed out" in payload["answer"]


def test_openapi_contains_required_routes(api_client: TestClient) -> None:
    response = api_client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert {
        "/health",
        "/sessions",
        "/sessions/{session_id}/messages",
        "/tasks/{task_id}",
        "/tasks/{task_id}/trace",
        "/artifacts/{artifact_id}",
    }.issubset(paths)
    assert "get" in paths["/sessions"]
    assert "get" in paths["/sessions/{session_id}"]
    assert "delete" in paths["/sessions/{session_id}"]


def test_session_history_lists_and_restores_saved_conversation(api_client: TestClient) -> None:
    first_session_id = create_session(api_client)
    first_message = send_message(api_client, first_session_id, "查询 TP53 的文献与序列")
    first_task_id = first_message["task_id"]

    second_session_id = create_session(api_client)
    send_message(api_client, second_session_id, "查询小鼠 Trp53")

    list_response = api_client.get("/sessions")
    assert list_response.status_code == 200
    sessions = list_response.json()["sessions"]
    assert [item["session_id"] for item in sessions] == [second_session_id, first_session_id]
    assert sessions[0]["title"] == "查询小鼠 Trp53"
    assert sessions[0]["message_count"] == 2
    assert sessions[0]["task_count"] == 1
    assert sessions[0]["latest_task_status"] == "completed"
    assert sessions[1]["title"] == "查询 TP53 的文献与序列"
    assert sessions[1]["preview"]

    detail_response = api_client.get(f"/sessions/{first_session_id}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["session_id"] == first_session_id
    assert detail["title"] == "查询 TP53 的文献与序列"
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][0]["content"] == "查询 TP53 的文献与序列"
    assert detail["messages"][1]["task_id"] == first_task_id
    assert detail["tasks"][0]["task_id"] == first_task_id
    assert detail["tasks"][0]["status"] == "completed"
    assert detail["tasks"][0]["evidence"][0]["data"]["pmid"] == "12345678"
    assert detail["tasks"][0]["artifacts"][0]["accession"] == "NM_000546.6"

    send_message(api_client, first_session_id, "继续查询 TP53")
    reordered = api_client.get("/sessions").json()["sessions"]
    assert reordered[0]["session_id"] == first_session_id
    assert reordered[0]["message_count"] == 4
    assert reordered[0]["task_count"] == 2


def test_empty_session_history_and_missing_session_detail(api_client: TestClient) -> None:
    empty_response = api_client.get("/sessions")
    assert empty_response.status_code == 200
    assert empty_response.json() == {"sessions": [], "next_cursor": None}

    detail_response = api_client.get("/sessions/not-a-session")
    assert detail_response.status_code == 404
    assert detail_response.json()["error"]["code"] == "NOT_FOUND"
    assert "not-a-session" in detail_response.json()["error"]["message"]


def test_delete_session_removes_owned_history_and_keeps_other_sessions(
    api_client: TestClient,
) -> None:
    kept_session_id = create_session(api_client)
    kept_message = send_message(api_client, kept_session_id, "保留这个会话")
    kept_task_id = kept_message["task_id"]

    deleted_session_id = create_session(api_client)
    deleted_message = send_message(api_client, deleted_session_id, "删除这个会话")
    deleted_task_id = deleted_message["task_id"]

    services = api_client.app.state.services
    assert services.session_repository.get(deleted_session_id) is not None
    assert services.session_repository.list_messages(deleted_session_id)
    assert services.task_repository.get_state(deleted_task_id) is not None
    assert services.tool_call_repository.list_for_task(deleted_task_id)
    assert services.usage_repository.list_for_task(deleted_task_id)

    response = api_client.delete(f"/sessions/{deleted_session_id}")

    assert response.status_code == 204
    assert response.content == b""
    assert services.session_repository.get(deleted_session_id) is None
    assert services.session_repository.list_messages(deleted_session_id) == []
    assert services.task_repository.get_state(deleted_task_id) is None
    assert services.tool_call_repository.list_for_task(deleted_task_id) == []
    assert services.usage_repository.list_for_task(deleted_task_id) == []

    remaining_sessions = api_client.get("/sessions").json()["sessions"]
    assert [item["session_id"] for item in remaining_sessions] == [kept_session_id]
    assert api_client.get(f"/sessions/{kept_session_id}").status_code == 200
    assert api_client.get(f"/tasks/{kept_task_id}").status_code == 200
    assert api_client.get(f"/sessions/{deleted_session_id}").status_code == 404


def test_compose_failure_still_persists_assistant_message(
    api_client: TestClient,
) -> None:
    session_id = create_session(api_client)

    response = api_client.post(
        f"/sessions/{session_id}/messages",
        json={"message": "compose-fail"},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"

    detail = api_client.get(f"/sessions/{session_id}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]
    assert "answer composer is offline" in detail["messages"][1]["content"]


def test_delete_session_removes_unreferenced_artifact_files(
    api_client: TestClient,
) -> None:
    session_id = create_session(api_client)
    send_message(api_client, session_id)

    artifact_path = (
        api_client.app.state.services.artifact_store.root
        / "sequences"
        / "NM_000546.6.fasta"
    )
    assert artifact_path.exists()

    response = api_client.delete(f"/sessions/{session_id}")

    assert response.status_code == 204
    assert not artifact_path.exists()


def test_delete_session_keeps_artifacts_referenced_by_other_sessions(
    api_client: TestClient,
) -> None:
    first_session_id = create_session(api_client)
    send_message(api_client, first_session_id, "第一个会话")
    second_session_id = create_session(api_client)
    send_message(api_client, second_session_id, "第二个会话")

    artifact_path = (
        api_client.app.state.services.artifact_store.root
        / "sequences"
        / "NM_000546.6.fasta"
    )

    assert api_client.delete(f"/sessions/{first_session_id}").status_code == 204
    assert artifact_path.exists()

    assert api_client.delete(f"/sessions/{second_session_id}").status_code == 204
    assert not artifact_path.exists()


def test_session_list_supports_pagination_and_search(api_client: TestClient) -> None:
    created = []
    for index in range(3):
        session_id = create_session(api_client)
        send_message(api_client, session_id, f"查询 TP53 第{index}轮")
        created.append(session_id)

    first_page = api_client.get("/sessions", params={"limit": 2}).json()
    assert [item["session_id"] for item in first_page["sessions"]] == list(
        reversed(created)
    )[:2]
    assert first_page["next_cursor"]

    second_page = api_client.get(
        "/sessions",
        params={"limit": 2, "cursor": first_page["next_cursor"]},
    ).json()
    assert [item["session_id"] for item in second_page["sessions"]] == [created[0]]
    assert second_page["next_cursor"] is None

    searched = api_client.get("/sessions", params={"q": "第1轮"}).json()
    assert [item["session_id"] for item in searched["sessions"]] == [created[1]]

    invalid = api_client.get("/sessions", params={"cursor": "not-a-cursor"})
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "INVALID_ARGUMENT"


def test_duplicate_client_message_id_reuses_stored_response(
    api_client: TestClient,
) -> None:
    session_id = create_session(api_client)
    payload = {"message": "查询 TP53", "client_message_id": "req-1"}

    first = api_client.post(f"/sessions/{session_id}/messages", json=payload)
    second = api_client.post(f"/sessions/{session_id}/messages", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["task_id"] == first.json()["task_id"]
    assert api_client.app.state.services.answer_composer.calls == 1

    detail = api_client.get(f"/sessions/{session_id}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]


def test_stream_endpoint_emits_step_answer_and_done(api_client: TestClient) -> None:
    session_id = create_session(api_client)

    with api_client.stream(
        "POST",
        f"/sessions/{session_id}/messages/stream",
        json={"message": "查询 TP53"},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())

    assert "event: step_started" in body
    assert "event: answer" in body
    assert "event: done" in body

    detail = api_client.get(f"/sessions/{session_id}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]


def test_stream_endpoint_reports_compose_failure(api_client: TestClient) -> None:
    session_id = create_session(api_client)

    with api_client.stream(
        "POST",
        f"/sessions/{session_id}/messages/stream",
        json={"message": "compose-fail"},
    ) as response:
        body = "".join(response.iter_text())

    assert "event: error" in body
    assert "answer composer is offline" in body
    assert "event: done" in body

    detail = api_client.get(f"/sessions/{session_id}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]


def test_delete_unknown_session_returns_not_found(api_client: TestClient) -> None:
    response = api_client.delete("/sessions/not-a-session")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    assert "not-a-session" in response.json()["error"]["message"]


def wait_for_task_events(api_client: TestClient, task_id: str) -> str:
    """Read the task event stream to completion and return the raw SSE body."""

    response = api_client.get(f"/tasks/{task_id}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return response.text


def test_turn_endpoint_runs_in_background_and_streams_events(
    api_client: TestClient,
) -> None:
    session_id = create_session(api_client)

    accepted = api_client.post(
        f"/sessions/{session_id}/turns",
        json={"message": "查询 TP53", "client_message_id": "turn-1"},
    )

    assert accepted.status_code == 202
    payload = accepted.json()
    assert payload["session_id"] == session_id
    assert payload["status"] == "queued"
    task_id = payload["task_id"]

    body = wait_for_task_events(api_client, task_id)

    assert "event: status" in body
    assert '"status": "queued"' in body
    assert '"status": "running"' in body
    assert "event: step_started" in body
    assert "event: answer" in body
    assert "event: done" in body
    assert "id: 1" in body

    detail = api_client.get(f"/sessions/{session_id}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]
    assert detail["tasks"][-1]["task_id"] == task_id
    assert detail["tasks"][-1]["status"] == "completed"

    resumed = api_client.get(
        f"/tasks/{task_id}/events",
        headers={"Last-Event-ID": "3"},
    ).text
    assert "event: step_started" not in resumed
    assert "event: done" in resumed


def test_duplicate_turn_returns_stored_answer(api_client: TestClient) -> None:
    session_id = create_session(api_client)
    request = {"message": "查询 TP53", "client_message_id": "turn-dup"}

    first = api_client.post(f"/sessions/{session_id}/turns", json=request)
    assert first.status_code == 202
    task_id = first.json()["task_id"]
    wait_for_task_events(api_client, task_id)

    second = api_client.post(f"/sessions/{session_id}/turns", json=request)

    assert second.status_code == 200
    assert second.json()["task_id"] == task_id
    assert "PMID 12345678" in second.json()["answer"]
    assert api_client.app.state.services.answer_composer.calls == 1

    detail = api_client.get(f"/sessions/{session_id}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]


def test_cancel_finished_turn_is_idempotent(api_client: TestClient) -> None:
    session_id = create_session(api_client)
    accepted = api_client.post(
        f"/sessions/{session_id}/turns",
        json={"message": "查询 TP53"},
    )
    task_id = accepted.json()["task_id"]
    wait_for_task_events(api_client, task_id)

    cancelled = api_client.post(f"/tasks/{task_id}/cancel")

    assert cancelled.status_code == 200
    assert cancelled.json() == {"task_id": task_id, "status": "completed"}


def test_unknown_task_events_and_cancel_return_not_found(api_client: TestClient) -> None:
    events = api_client.get("/tasks/missing-task/events")
    cancelled = api_client.post("/tasks/missing-task/cancel")

    assert events.status_code == 404
    assert events.json()["error"]["code"] == "NOT_FOUND"
    assert cancelled.status_code == 404
    assert cancelled.json()["error"]["code"] == "NOT_FOUND"


def test_turn_submission_requires_existing_session(api_client: TestClient) -> None:
    response = api_client.post(
        "/sessions/missing-session/turns",
        json={"message": "查询 TP53"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"

