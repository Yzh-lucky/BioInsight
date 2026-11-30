from pathlib import Path
from typing import Any

import httpx
import pytest

from bioinsight.ui.streamlit_app import (
    APIRequestError,
    BioInsightAPIClient,
    artifact_download_id,
)


def json_response(
    request: httpx.Request,
    status_code: int,
    payload: dict[str, Any],
) -> httpx.Response:
    return httpx.Response(status_code, request=request, json=payload)


def test_client_creates_session_without_api_key_header() -> None:
    captured_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(request.headers)
        return json_response(request, 201, {"session_id": "session-1"})

    client = BioInsightAPIClient(
        "http://api.example.test",
        transport=httpx.MockTransport(handler),
    )

    session_id = client.create_session()

    assert session_id == "session-1"
    assert "authorization" not in captured_headers[0]
    assert "x-api-key" not in captured_headers[0]
    assert client.base_url == "http://api.example.test"


def test_client_sends_message_and_validates_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/sessions/session-1/messages"
        assert request.content == b'{"message":"Query TP53"}'
        return json_response(
            request,
            200,
            {
                "session_id": "session-1",
                "task_id": "task-1",
                "status": "completed",
                "answer": "TP53 answer [1]",
                "answer_status": "complete",
                "citations": [],
                "evidence": [],
                "artifacts": [],
                "errors": [],
                "clarification_needed": None,
            },
        )

    client = BioInsightAPIClient(
        "http://api.example.test",
        transport=httpx.MockTransport(handler),
    )

    response = client.send_message("session-1", "Query TP53")

    assert response.task_id == "task-1"
    assert response.status.value == "completed"
    assert response.answer == "TP53 answer [1]"


def test_client_downloads_artifact_and_trace() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/artifacts/sequences/NM_000546.6.fasta":
            return httpx.Response(200, request=request, content=b">sequence\nACGT\n")
        if request.url.path == "/tasks/task-1/trace":
            return json_response(
                request,
                200,
                {
                    "task_id": "task-1",
                    "status": "completed",
                    "steps": [],
                    "tool_calls": [],
                    "llm_usage": [],
                    "messages": [],
                },
            )
        return json_response(
            request,
            404,
            {"error": {"code": "NOT_FOUND", "message": "missing"}},
        )

    client = BioInsightAPIClient(
        "http://api.example.test",
        transport=httpx.MockTransport(handler),
    )

    content = client.download_artifact("sequences/NM_000546.6.fasta")
    trace = client.get_trace("task-1")

    assert content == b">sequence\nACGT\n"
    assert trace.task_id == "task-1"


def test_client_parses_unified_api_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response(
            request,
            404,
            {
                "error": {
                    "code": "NOT_FOUND",
                    "message": "session not found",
                    "retryable": False,
                    "details": {"session_id": "missing"},
                    "suggestions": [],
                }
            },
        )

    client = BioInsightAPIClient(
        "http://api.example.test",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(APIRequestError) as exc_info:
        client.send_message("missing", "hello")

    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "NOT_FOUND"
    assert exc_info.value.message == "session not found"


def test_artifact_download_id_extracts_relative_path() -> None:
    artifact = {
        "accession": "NM_000546.6",
        "artifact_path": "/srv/bioinsight/data/artifacts/sequences/NM_000546.6.fasta",
    }

    assert artifact_download_id(artifact) == "sequences/NM_000546.6.fasta"


def test_artifact_download_id_falls_back_to_canonical_sequence_path() -> None:
    artifact = {
        "accession": "NM_000546.6",
        "artifact_path": str(Path("custom") / "NM_000546.6.fasta"),
    }

    assert artifact_download_id(artifact) == "sequences/NM_000546.6.fasta"


def test_ui_source_contains_no_server_api_key_references() -> None:
    source = Path("src/bioinsight/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "LLM_API_KEY" not in source
    assert "llm_api_key" not in source
    assert "deepseek" not in source.lower()