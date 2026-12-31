"""Centralized SQLite/MySQL read-only connection and introspection helpers."""
from __future__ import annotations

import os
import logging
from pathlib import Path
import sqlite3
import time

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
DEFAULT_DB_PATH = ROOT / "data" / "warehouse.db"
LOGGER = logging.getLogger(__name__)


def current_engine() -> str:
    engine = os.getenv("DB_ENGINE", "sqlite").strip().casefold()
    if engine not in {"sqlite", "mysql"}:
        raise ValueError("DB_ENGINE must be sqlite or mysql")
    return engine


def connect_read_only(engine: str | None = None, db_path: str | Path = DEFAULT_DB_PATH, timeout_seconds: float = 5.0):
    engine = (engine or current_engine()).casefold()
    if engine == "sqlite":
        path = Path(db_path).resolve()
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=timeout_seconds)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        deadline = time.monotonic() + timeout_seconds
        connection.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
        return connection, "read_only"
    if engine != "mysql":
        raise ValueError("DB_ENGINE must be sqlite or mysql")
    import mysql.connector
    ro_user = os.getenv("MYSQL_READONLY_USER", "").strip()
    ro_password = os.getenv("MYSQL_READONLY_PASSWORD", "")
    session = "read_only_user" if ro_user else "shared_account"
    LOGGER.info("MySQL read-only session identity=%s", session)
    connection = mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"), port=int(os.getenv("MYSQL_PORT", "3306")),
        database=os.getenv("MYSQL_DATABASE", "ecommerce_profit_leakage"),
        user=ro_user or os.getenv("MYSQL_USER", "app_user"),
        password=ro_password if ro_user else os.getenv("MYSQL_PASSWORD", ""),
        connection_timeout=5, autocommit=False,
    )
    cursor = connection.cursor()
    cursor.execute("SET SESSION TRANSACTION READ ONLY")
    cursor.execute("SET SESSION MAX_EXECUTION_TIME=5000")
    connection.start_transaction(readonly=True)
    return connection, session


def close_read_only(connection, engine: str) -> None:
    try:
        if engine == "mysql":
            connection.rollback()
    finally:
        connection.close()


def select_rows(connection, engine: str, sql: str, params: tuple | list = ()) -> tuple[list[str], list[dict]]:
    if engine == "sqlite":
        cursor = connection.execute(sql, params)
        columns = [column[0] for column in cursor.description or []]
        rows = [dict(row) for row in cursor.fetchall()]
        return columns, rows
    cursor = connection.cursor(dictionary=True)
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    return list(cursor.column_names), [dict(row) for row in rows]


def introspect_views(engine: str | None = None, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, list[dict[str, str]]]:
    engine = (engine or current_engine()).casefold()
    from ai.sql_guard import ALLOWED_RELATIONS
    connection, _ = connect_read_only(engine, db_path)
    try:
        result = {}
        for view in sorted(ALLOWED_RELATIONS):
            if engine == "sqlite":
                cursor = connection.execute(f"PRAGMA table_info('{view}')")
                result[view] = [{"name": str(row[1]), "type": str(row[2])} for row in cursor.fetchall()]
            else:
                _, rows = select_rows(connection, engine,
                    "SELECT COLUMN_NAME AS name, DATA_TYPE AS type FROM information_schema.columns "
                    "WHERE table_schema = DATABASE() AND table_name = %s ORDER BY ordinal_position", (view,))
                result[view] = [{"name": str(row["name"]), "type": str(row["type"])} for row in rows]
        return result
    finally:
        close_read_only(connection, engine)
