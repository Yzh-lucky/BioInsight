"""Runtime settings endpoints backing the desktop settings drawer."""

from __future__ import annotations

import re
from typing import NoReturn

import httpx
from fastapi import APIRouter, HTTPException, Request

from bioinsight.api.schemas import (
    LLMSettingsUpdate,
    LLMSettingsView,
    NCBISettingsUpdate,
    NCBISettingsView,
    SettingsUpdate,
    SettingsView,
)
from bioinsight.api.settings_store import mask_secret, update_env_file
from bioinsight.config import Settings, writable_env_file
from bioinsight.core.errors import ErrorCode

router = APIRouter(tags=["settings"])

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PROBE_TIMEOUT_SECONDS = 8.0


def _settings(request: Request) -> Settings:
    return request.app.state.services.settings


def _view(settings: Settings, *, restart_required: bool) -> SettingsView:
    stored_llm_key = settings.llm_api_key.get_secret_value()
    stored_ncbi_key = settings.ncbi_api_key.get_secret_value() if settings.ncbi_api_key else None
    return SettingsView(
        llm=LLMSettingsView(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key_masked=mask_secret(stored_llm_key),
            has_api_key=bool(stored_llm_key),
        ),
        ncbi=NCBISettingsView(
            email=settings.ncbi_email,
            api_key_masked=mask_secret(stored_ncbi_key),
            has_api_key=bool(stored_ncbi_key),
        ),
        env_file=str(writable_env_file()),
        restart_required=restart_required,
    )


def _reject(message: str, *, code: str = ErrorCode.INVALID_ARGUMENT.value) -> NoReturn:
    raise HTTPException(status_code=400, detail={"code": code, "message": message})


@router.get("/settings", response_model=SettingsView)
def read_settings(request: Request) -> SettingsView:
    """Return the active configuration with secrets masked."""

    return _view(_settings(request), restart_required=False)


@router.put("/settings", response_model=SettingsView)
async def update_settings(payload: SettingsUpdate, request: Request) -> SettingsView:
    """Persist the changed fields into `.env` and reload the configuration in place."""

    # 延迟导入：api.app 在模块加载时已经 include 了本路由，顶层导入会构成循环
    from bioinsight.api.app import close_app_services, reload_app_services

    settings = _settings(request)
    llm = payload.llm or LLMSettingsUpdate()
    ncbi = payload.ncbi or NCBISettingsUpdate()

    base_url = (llm.base_url or settings.llm_base_url).strip()
    model = (llm.model or settings.llm_model).strip()
    email = (ncbi.email or settings.ncbi_email).strip()
    llm_key = llm.api_key.strip() if llm.api_key else None
    ncbi_key = ncbi.api_key.strip() if ncbi.api_key else None

    if not base_url.startswith(("http://", "https://")):
        _reject("模型地址必须以 http:// 或 https:// 开头")
    if not model:
        _reject("模型名称不能为空")
    if not _EMAIL_PATTERN.match(email):
        _reject("NCBI 邮箱格式不正确，需要填写可接收邮件的地址")

    if payload.verify:
        await _probe_llm(base_url, model, llm_key or settings.llm_api_key.get_secret_value())

    updates: dict[str, str | None] = {
        "LLM_BASE_URL": base_url,
        "LLM_MODEL": model,
        "NCBI_EMAIL": email,
        "LLM_API_KEY": llm_key,
        "NCBI_API_KEY": ncbi_key,
    }
    update_env_file(writable_env_file(), updates)
    # 热更新：只重建依赖配置的 gateway / tools / runtime，数据库与会话保持不动
    previous_services = request.app.state.services
    try:
        request.app.state.services = reload_app_services(previous_services)
        await close_app_services(previous_services)
    except Exception as exc:  # noqa: BLE001 - 配置文件已写入，需要把真实原因透出给前端
        raise HTTPException(
            status_code=500,
            detail={
                "code": ErrorCode.INTERNAL_ERROR.value,
                "message": f"配置已写入，但重新加载失败：{exc}",
            },
        ) from exc
    return _view(request.app.state.services.settings, restart_required=False)


def _upstream_message(response: httpx.Response) -> str:
    """Pull the provider's own error text so the drawer can show the real reason."""

    try:
        payload = response.json()
    except ValueError:
        return response.text[:120]
    detail = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message")
        if message:
            return str(message)[:160]
    return response.text[:120]


async def _probe_llm(base_url: str, model: str, api_key: str) -> None:
    """Send one cheap request so a broken configuration never reaches `.env`."""

    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_SECONDS) as client:
            response = await client.post(endpoint, headers=headers, json=body)
    except httpx.TimeoutException:
        _reject("连接模型服务超时，请检查网络或稍后重试", code=ErrorCode.TIMEOUT.value)
    except httpx.HTTPError as exc:
        _reject(f"无法连接模型服务：{exc.__class__.__name__}")

    if response.status_code in (401, 403):
        _reject(
            f"API Key 无效或没有访问权限：{_upstream_message(response)}",
            code=ErrorCode.PERMISSION_DENIED.value,
        )
    if response.status_code == 404:
        _reject("接口地址或模型名称不存在，请检查 base URL 与模型名")
    if response.status_code >= 400:
        _reject(f"模型服务返回 {response.status_code}：{_upstream_message(response)}")


__all__ = ["router"]
