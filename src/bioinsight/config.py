import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ALLOWED_LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})
_DATA_DIR_ENV = "BIOINSIGHT_DATA_DIR"


def _data_dir() -> Path | None:
    """Return the desktop data directory when the shell configured one."""

    raw = os.environ.get(_DATA_DIR_ENV, "").strip()
    return Path(raw).expanduser() if raw else None


def _env_files() -> tuple[Path, ...]:
    """Search `.env` in the working directory first, then in the desktop data directory."""

    data_dir = _data_dir()
    if data_dir is None:
        return (Path(".env"),)
    return (Path(".env"), data_dir / ".env")


def writable_env_file() -> Path:
    """Return the `.env` file that overrides everything else for this process.

    pydantic-settings reads later entries with higher priority, so the desktop data
    directory wins when the shell configured one.
    """

    data_dir = _data_dir()
    if data_dir is None:
        return Path(".env").resolve()
    return (data_dir / ".env").resolve()


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=_env_files(),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    environment: str = Field(default="development", validation_alias="BIOINSIGHT_ENV")
    log_level: str = "INFO"

    llm_provider: str = "deepseek"
    llm_base_url: str = Field(min_length=1)
    llm_model: str = Field(min_length=1)
    llm_api_key: SecretStr = Field(min_length=1)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0, le=10)

    ncbi_api_key: SecretStr | None = None
    ncbi_email: str = Field(min_length=1)
    ncbi_tool: str = Field(default="bioinsight", min_length=1)

    database_url: str = Field(default="sqlite:///./data/bioinsight.db", min_length=1)
    artifact_dir: Path = Path("./data/artifacts")

    agent_max_steps: int = Field(default=12, gt=0, le=100)
    agent_max_concurrent_tasks: int = Field(default=3, ge=1, le=16)
    tool_max_retries: int = Field(default=2, ge=0, le=10)
    # 追问复用历史证据时，超过这个天数的文献结论要在答案里标注为过期
    evidence_max_age_days: int = Field(default=30, ge=1, le=3650)
    # NCBI 建议无 API key 时不超过 3 次/秒，有 key 可放宽
    ncbi_requests_per_second: float = Field(default=3.0, gt=0, le=50)
    # 同一 URL+参数在该时间窗内直接走缓存；设为 0 关闭缓存
    ncbi_cache_ttl_seconds: int = Field(default=1800, ge=0, le=86400)

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in _ALLOWED_LOG_LEVELS:
            allowed = ", ".join(sorted(_ALLOWED_LOG_LEVELS))
            raise ValueError(f"log level must be one of: {allowed}")
        return normalized

    @model_validator(mode="before")
    @classmethod
    def apply_data_dir(cls, values: Any) -> Any:
        """Keep the database and artifacts inside the desktop data directory."""

        if not isinstance(values, dict):
            return values
        data_dir = _data_dir()
        if data_dir is None:
            return values
        root = data_dir.resolve()
        values.setdefault("database_url", f"sqlite:///{(root / 'bioinsight.db').as_posix()}")
        values.setdefault("artifact_dir", root / "artifacts")
        return values


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""

    return Settings()  # type: ignore[call-arg]
