from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from bioinsight.config import get_settings
from bioinsight.storage.models import Base


def _enable_sqlite_foreign_keys(dbapi_connection: Any, connection_record: Any) -> None:
    """每个连接都要打开的 SQLite 设置。

    WAL 让读写互不阻塞，busy_timeout 让并发写等待而不是直接报 "database is locked"，
    这是多个会话任务同时落库的前提。
    """

    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def get_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine for the configured or supplied database URL."""

    url = database_url or get_settings().database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


def init_db(engine: Engine) -> None:
    """Create all known tables on the supplied engine."""

    Base.metadata.create_all(engine)
    _ensure_session_title_column(engine)
    _ensure_session_updated_at_column(engine)


def _ensure_session_title_column(engine: Engine) -> None:
    """老库的 sessions 表没有 title 列，这里补一列用于自定义会话名。"""

    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as connection:
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(sessions)")}
        if "title" not in columns:
            connection.exec_driver_sql("ALTER TABLE sessions ADD COLUMN title VARCHAR(200)")


def _ensure_session_updated_at_column(engine: Engine) -> None:
    """老库补 updated_at 列，分页排序依赖它，历史行回填为创建时间。"""

    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as connection:
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(sessions)")}
        if "updated_at" not in columns:
            connection.exec_driver_sql("ALTER TABLE sessions ADD COLUMN updated_at DATETIME")
            connection.exec_driver_sql(
                "UPDATE sessions SET updated_at = created_at WHERE updated_at IS NULL"
            )


def get_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
