import os
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx
import streamlit as st

from bioinsight.api.schemas import (
    HealthResponse,
    MessageResponse,
    SessionCreateResponse,
    TaskTraceResponse,
)


class APIRequestError(Exception):
    """User-safe representation of an API or network failure."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.details = details or {}


class BioInsightAPIClient:
    """Synchronous client used by the Streamlit process to call the backend API."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout_seconds,
            transport=transport,
        )

    def health(self) -> HealthResponse:
        return HealthResponse.model_validate(self._request("GET", "/health"))

    def create_session(self) -> str:
        payload = self._request("POST", "/sessions")
        return SessionCreateResponse.model_validate(payload).session_id

    def send_message(self, session_id: str, message: str) -> MessageResponse:
        payload = self._request(
            "POST",
            f"/sessions/{quote(session_id, safe='')}/messages",
            json={"message": message},
        )
        return MessageResponse.model_validate(payload)

    def get_trace(self, task_id: str) -> TaskTraceResponse:
        payload = self._request(
            "GET",
            f"/tasks/{quote(task_id, safe='')}/trace",
        )
        return TaskTraceResponse.model_validate(payload)

    def download_artifact(self, artifact_id: str) -> bytes:
        try:
            response = self._client.get(
                f"/artifacts/{quote(artifact_id, safe='/')}",
            )
        except httpx.HTTPError as exc:
            raise APIRequestError(
                code="NETWORK_ERROR",
                message=f"无法连接 BioInsight API：{exc}",
                status_code=0,
            ) from exc
        self._raise_for_error(response)
        return response.content

    def close(self) -> None:
        self._client.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = self._client.request(method, path, json=json)
        except httpx.HTTPError as exc:
            raise APIRequestError(
                code="NETWORK_ERROR",
                message=f"无法连接 BioInsight API：{exc}",
                status_code=0,
            ) from exc
        self._raise_for_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise APIRequestError(
                code="INVALID_RESPONSE",
                message="BioInsight API 返回了无法解析的响应。",
                status_code=response.status_code,
            ) from exc
        if not isinstance(payload, dict):
            raise APIRequestError(
                code="INVALID_RESPONSE",
                message="BioInsight API 返回了无效的响应结构。",
                status_code=response.status_code,
            )
        return payload

    @staticmethod
    def _raise_for_error(response: httpx.Response) -> None:
        if response.is_success:
            return
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        error = payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict):
            error = {}
        raise APIRequestError(
            code=str(error.get("code", f"HTTP_{response.status_code}")),
            message=str(error.get("message", f"API request failed: {response.status_code}")),
            status_code=response.status_code,
            retryable=bool(error.get("retryable", False)),
            details=error.get("details") if isinstance(error.get("details"), dict) else {},
        )


def artifact_download_id(artifact: dict[str, Any]) -> str:
    raw_path = str(artifact.get("artifact_path", ""))
    parts = Path(raw_path).parts
    artifact_indexes = [index for index, part in enumerate(parts) if part == "artifacts"]
    if artifact_indexes:
        relative = parts[artifact_indexes[-1] + 1 :]
        if relative:
            return PurePosixPath(*relative).as_posix()
    accession = str(artifact.get("accession", "sequence.fasta"))
    return f"sequences/{accession}.fasta"


@st.cache_resource
def _default_client(base_url: str) -> BioInsightAPIClient:
    return BioInsightAPIClient(base_url)


def _init_state() -> None:
    defaults: dict[str, Any] = {
        "session_id": None,
        "chat_messages": [],
        "latest_task_id": None,
        "latest_trace": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _start_new_session(client: BioInsightAPIClient) -> bool:
    try:
        session_id = client.create_session()
    except APIRequestError as exc:
        st.error(f"创建会话失败 [{exc.code}]：{exc.message}")
        return False
    st.session_state.session_id = session_id
    st.session_state.chat_messages = []
    st.session_state.latest_task_id = None
    st.session_state.latest_trace = None
    return True


def _evidence_values(payload: dict[str, Any]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for item in payload.get("evidence", []):
        data = item.get("data") if isinstance(item, dict) else None
        if isinstance(data, list):
            values.extend(value for value in data if isinstance(value, dict))
        elif isinstance(data, dict):
            values.append(data)
    return values


def _render_articles(payload: dict[str, Any]) -> None:
    articles = [
        value
        for value in _evidence_values(payload)
        if isinstance(value.get("pmid"), str) and isinstance(value.get("title"), str)
    ]
    if not articles:
        return
    st.subheader("文献结果")
    for article in articles:
        with st.container(border=True):
            st.markdown(f"**{article['title']}**")
            metadata = [f"PMID: {article['pmid']}"]
            if article.get("journal"):
                metadata.append(str(article["journal"]))
            if article.get("doi"):
                metadata.append(f"DOI: {article['doi']}")
            st.caption(" | ".join(metadata))
            if article.get("abstract_available") and article.get("abstract"):
                with st.expander("查看摘要"):
                    st.text(str(article["abstract"]))
            else:
                st.warning("摘要不可用")


def _render_citations(payload: dict[str, Any]) -> None:
    citations = payload.get("citations", [])
    if not citations:
        return
    with st.expander("引用与来源", expanded=True):
        for citation in citations:
            if citation.get("kind") == "artifact":
                st.write(
                    f"Accession {citation.get('accession')} · "
                    f"{citation.get('species')} · {citation.get('length')} bp · "
                    f"{citation.get('source')} · {citation.get('retrieved_at')}"
                )
            elif citation.get("pmid"):
                st.write(
                    f"PMID {citation.get('pmid')} · "
                    f"DOI {citation.get('doi') or '不可用'} · "
                    f"{citation.get('source')} · {citation.get('retrieved_at')}"
                )


def _render_artifacts(
    payload: dict[str, Any],
    *,
    client: BioInsightAPIClient,
    task_id: str,
) -> None:
    artifacts = payload.get("artifacts", [])
    if not artifacts:
        return
    st.subheader("序列结果")
    for index, artifact in enumerate(artifacts):
        with st.container(border=True):
            st.markdown(f"**{artifact.get('accession', '未知序列')}**")
            st.caption(
                f"类型: {artifact.get('sequence_type')} | "
                f"物种: {artifact.get('species')} | "
                f"长度: {artifact.get('length')} bp"
            )
            st.write(f"来源：{artifact.get('source_url')}")
            st.caption(f"检索时间：{artifact.get('retrieved_at')}")
            artifact_id = artifact_download_id(artifact)
            try:
                content = client.download_artifact(artifact_id)
            except APIRequestError as exc:
                st.error(f"下载失败 [{exc.code}]：{exc.message}")
                continue
            filename = Path(str(artifact.get("artifact_path", "sequence.fasta"))).name
            st.download_button(
                "下载 FASTA",
                data=content,
                file_name=filename,
                mime="text/plain",
                key=f"download-{task_id}-{index}",
            )


def _render_errors(payload: dict[str, Any]) -> None:
    for error in payload.get("errors", []):
        st.error(f"{error.get('code', 'ERROR')}：{error.get('message', '未知错误')}")


def _render_assistant_message(
    payload: dict[str, Any],
    *,
    client: BioInsightAPIClient,
    task_id: str,
) -> None:
    if payload.get("answer"):
        st.markdown(str(payload["answer"]))
    if payload.get("clarification_needed"):
        st.warning(str(payload["clarification_needed"]))
    _render_errors(payload)
    _render_citations(payload)
    _render_articles(payload)
    _render_artifacts(payload, client=client, task_id=task_id)


def _render_trace(client: BioInsightAPIClient) -> None:
    task_id = st.session_state.latest_task_id
    with st.expander("调试 Trace（默认折叠）", expanded=False):
        if not task_id:
            st.caption("发送消息后可加载任务 trace。")
            return
        if st.button("加载 / 刷新 Trace", key=f"trace-button-{task_id}"):
            try:
                trace = client.get_trace(task_id)
            except APIRequestError as exc:
                st.error(f"Trace 加载失败 [{exc.code}]：{exc.message}")
            else:
                st.session_state.latest_trace = trace.model_dump(mode="json")
        if st.session_state.latest_trace:
            st.json(st.session_state.latest_trace)


def main(client: BioInsightAPIClient | None = None) -> None:
    st.set_page_config(
        page_title="BioInsight",
        page_icon="🧬",
        layout="wide",
    )
    st.title("🧬 BioInsight")
    st.caption("生物医学文献与 NCBI RefSeq 序列检索 Agent")

    api_url = os.getenv("BIOINSIGHT_API_URL", "http://127.0.0.1:8000")
    active_client = client or _default_client(api_url)
    _init_state()

    with st.sidebar:
        st.header("会话")
        st.caption(f"API: {api_url}")
        st.caption("服务端凭据仅由后端环境变量管理。")
        if st.button("新建会话", use_container_width=True):
            if _start_new_session(active_client):
                st.rerun()

    try:
        health = active_client.health()
    except APIRequestError as exc:
        st.error(f"无法连接 BioInsight API [{exc.code}]：{exc.message}")
        st.info("请先启动 FastAPI 服务，并确认 BIOINSIGHT_API_URL 配置正确。")
        return
    st.success(f"API 在线 · 环境：{health.environment}")

    if st.session_state.session_id is None and not _start_new_session(active_client):
        return

    for message in st.session_state.chat_messages:
        role = message.get("role")
        with st.chat_message(role):
            if role == "assistant":
                _render_assistant_message(
                    message.get("payload", {}),
                    client=active_client,
                    task_id=str(message.get("task_id", "")),
                )
            else:
                st.markdown(str(message.get("content", "")))

    prompt = st.chat_input("例如：查询人类 TP53 的最新文献并获取规范转录本序列")
    if prompt:
        st.session_state.chat_messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("BioInsight 正在检索与整理证据..."):
                try:
                    response = active_client.send_message(
                        st.session_state.session_id,
                        prompt,
                    )
                except APIRequestError as exc:
                    payload = {
                        "status": "failed",
                        "answer": None,
                        "errors": [{"code": exc.code, "message": exc.message}],
                    }
                    task_id = ""
                else:
                    payload = response.model_dump(mode="json")
                    task_id = response.task_id
                    st.session_state.latest_task_id = task_id
                    st.session_state.latest_trace = None
                st.session_state.chat_messages.append(
                    {
                        "role": "assistant",
                        "payload": payload,
                        "task_id": task_id,
                    }
                )
        st.rerun()

    _render_trace(active_client)


if __name__ == "__main__":
    main()