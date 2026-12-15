from pathlib import Path

from bioinsight.api.settings_store import mask_secret, read_env_values, update_env_file


def test_mask_secret_keeps_only_prefix_and_suffix() -> None:
    masked = mask_secret("sk-1234567890abcd")

    assert masked is not None
    assert masked.startswith("sk-")
    assert masked.endswith("abcd")
    assert "1234567890" not in masked


def test_mask_secret_handles_missing_and_short_values() -> None:
    assert mask_secret(None) is None
    assert mask_secret("") is None
    assert mask_secret("abc") == "••••"


def test_update_env_file_preserves_comments_and_unrelated_keys(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "# 模型配置\nLLM_MODEL=old-model\nNCBI_EMAIL=old@example.com\n",
        encoding="utf-8",
    )

    update_env_file(
        env,
        {"LLM_MODEL": "new-model", "LLM_API_KEY": "sk-new", "NCBI_API_KEY": None},
    )

    text = env.read_text(encoding="utf-8")
    assert "# 模型配置" in text
    assert "LLM_MODEL=new-model" in text
    assert "LLM_API_KEY=sk-new" in text
    assert "NCBI_EMAIL=old@example.com" in text

    values = read_env_values(env)
    assert values["LLM_MODEL"] == "new-model"
    assert "NCBI_API_KEY" not in values


def test_update_env_file_creates_missing_file(tmp_path: Path) -> None:
    env = tmp_path / "nested" / ".env"

    update_env_file(env, {"LLM_BASE_URL": "https://api.deepseek.com"})

    assert env.read_text(encoding="utf-8") == "LLM_BASE_URL=https://api.deepseek.com\n"
