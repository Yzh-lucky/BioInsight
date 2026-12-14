from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pydantic import ValidationError

from bioinsight.config import Settings

ENV_NAMES = [
    "BIOINSIGHT_ENV",
    "LOG_LEVEL",
    "LLM_PROVIDER",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "NCBI_API_KEY",
    "NCBI_EMAIL",
    "NCBI_TOOL",
    "DATABASE_URL",
    "ARTIFACT_DIR",
    "AGENT_MAX_STEPS",
    "TOOL_MAX_RETRIES",
    "BIOINSIGHT_DATA_DIR",
]


@pytest.fixture(autouse=True)
def clear_settings_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_required_settings_are_enforced() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    message = str(exc_info.value)
    for field_name in ("llm_base_url", "llm_model", "llm_api_key", "ncbi_email"):
        assert field_name in message


def test_settings_defaults_are_applied() -> None:
    settings = Settings(
        _env_file=None,
        llm_base_url="https://api.deepseek.com",
        llm_model="deepseek-v4-flash",
        llm_api_key="test-key",
        ncbi_email="developer@example.com",
    )

    assert settings.environment == "development"
    assert settings.log_level == "INFO"
    assert settings.llm_provider == "deepseek"
    assert settings.llm_api_key.get_secret_value() == "test-key"
    assert settings.llm_timeout_seconds == 60.0
    assert settings.llm_max_retries == 2
    assert settings.ncbi_api_key is None
    assert settings.ncbi_tool == "bioinsight"
    assert settings.database_url == "sqlite:///./data/bioinsight.db"
    assert settings.artifact_dir == Path("./data/artifacts")
    assert settings.agent_max_steps == 12
    assert settings.tool_max_retries == 2


def test_data_directory_relocates_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = Path(__file__).resolve().parents[2]
    with TemporaryDirectory(dir=project_root) as temp_dir:
        monkeypatch.setenv("BIOINSIGHT_DATA_DIR", temp_dir)

        settings = Settings(
            _env_file=None,
            llm_base_url="https://api.deepseek.com",
            llm_model="deepseek-v4-flash",
            llm_api_key="test-key",
            ncbi_email="developer@example.com",
        )

        root = Path(temp_dir).resolve()
        assert settings.database_url == f"sqlite:///{(root / 'bioinsight.db').as_posix()}"
        assert settings.artifact_dir == root / "artifacts"


def test_explicit_storage_settings_win_over_data_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = Path(__file__).resolve().parents[2]
    with TemporaryDirectory(dir=project_root) as temp_dir:
        monkeypatch.setenv("BIOINSIGHT_DATA_DIR", temp_dir)

        settings = Settings(
            _env_file=None,
            llm_base_url="https://api.deepseek.com",
            llm_model="deepseek-v4-flash",
            llm_api_key="test-key",
            ncbi_email="developer@example.com",
            database_url="sqlite:///custom/custom.db",
        )

        assert settings.database_url == "sqlite:///custom/custom.db"


def test_settings_load_from_dotenv() -> None:
    project_root = Path(__file__).resolve().parents[2]
    with TemporaryDirectory(dir=project_root) as temp_dir:
        env_file = Path(temp_dir) / "test.env"
        env_file.write_text(
            "\n".join(
                [
                    "BIOINSIGHT_ENV=test",
                    "LOG_LEVEL=DEBUG",
                    "LLM_BASE_URL=https://example.test/v1",
                    "LLM_MODEL=test-model",
                    "LLM_API_KEY=dotenv-key",
                    "NCBI_EMAIL=dotenv@example.com",
                    "NCBI_API_KEY=dotenv-ncbi-key",
                    "AGENT_MAX_STEPS=5",
                ]
            ),
            encoding="utf-8",
        )

        settings = Settings(_env_file=env_file)

    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"
    assert settings.llm_base_url == "https://example.test/v1"
    assert settings.llm_model == "test-model"
    assert settings.llm_api_key.get_secret_value() == "dotenv-key"
    assert settings.ncbi_email == "dotenv@example.com"
    assert settings.ncbi_api_key is not None
    assert settings.ncbi_api_key.get_secret_value() == "dotenv-ncbi-key"
    assert settings.agent_max_steps == 5
