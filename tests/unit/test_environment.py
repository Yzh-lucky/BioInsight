import importlib
import sqlite3

import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "fastapi",
        "uvicorn",
        "pydantic",
        "pydantic_settings",
        "httpx",
        "openai",
        "tenacity",
        "sqlalchemy",
        "streamlit",
        "pytest",
        "pytest_asyncio",
        "ruff",
        "mypy",
    ],
)
def test_core_dependency_imports(module_name: str) -> None:
    assert importlib.import_module(module_name) is not None


def test_sqlite_read_write() -> None:
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        connection.execute("INSERT INTO items (name) VALUES (?)", ("bioinsight",))
        row = connection.execute("SELECT id, name FROM items").fetchone()

    assert row == (1, "bioinsight")
    assert sqlite3.sqlite_version
