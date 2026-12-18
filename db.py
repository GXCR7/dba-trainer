# -*- coding: utf-8 -*-
"""SQLite 连接管理与建表（仅使用标准库 sqlite3，不引入 ORM）。"""

import os
import sqlite3
from contextlib import contextmanager

import config

# 建表顺序：被引用表在前
TABLE_ORDER = [
    "users",
    "work_orders",
    "explain_results",
    "interventions",
    "submissions",
    "knowledge_docs",
    "knowledge_chunks",
    "qa_logs",
]

DDL_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        username     TEXT UNIQUE NOT NULL,
        display_name TEXT,
        role         TEXT,
        dept         TEXT,
        cohort       TEXT,
        created_at   TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS work_orders (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        order_no       TEXT UNIQUE NOT NULL,
        title          TEXT NOT NULL,
        scene_desc     TEXT,
        sql_text       TEXT NOT NULL,
        affected_users INTEGER DEFAULT 0,
        cost_ms        INTEGER DEFAULT 0,
        db_version     TEXT DEFAULT 'MySQL 8.0',
        status         TEXT DEFAULT 'pending',
        expected_solution TEXT,
        created_at     TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS explain_results (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id      INTEGER NOT NULL REFERENCES work_orders(id) ON DELETE CASCADE,
        row_seq       INTEGER,
        explain_id    INTEGER,
        select_type   TEXT,
        table_name    TEXT,
        type          TEXT,
        possible_keys TEXT,
        key_used      TEXT,
        key_len       TEXT,
        ref           TEXT,
        rows_examined INTEGER,
        filtered      REAL,
        extra         TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS interventions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        code         TEXT UNIQUE NOT NULL,
        category     TEXT,
        title        TEXT,
        description  TEXT,
        param_schema TEXT,
        base_weight  INTEGER DEFAULT 10,
        enabled      INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS submissions (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id           INTEGER NOT NULL REFERENCES work_orders(id) ON DELETE CASCADE,
        user_id            INTEGER REFERENCES users(id),
        intervention_codes TEXT,
        params             TEXT,
        score              INTEGER,
        verdict            TEXT,
        comments_json      TEXT,
        rows_before        INTEGER,
        rows_after         INTEGER,
        created_at         TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS knowledge_docs (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        title       TEXT NOT NULL,
        source_path TEXT,
        doc_type    TEXT,
        chunk_count INTEGER DEFAULT 0,
        indexed_at  TEXT,
        created_at  TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS knowledge_chunks (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        doc_id        INTEGER NOT NULL REFERENCES knowledge_docs(id) ON DELETE CASCADE,
        chunk_index   INTEGER,
        content       TEXT,
        char_len      INTEGER,
        section_title TEXT,
        vector_id     TEXT,
        created_at    TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qa_logs (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id        INTEGER REFERENCES users(id),
        order_id       INTEGER REFERENCES work_orders(id),
        question       TEXT,
        answer         TEXT,
        citations_json TEXT,
        mode           TEXT,
        latency_ms     INTEGER,
        created_at     TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_explain_order ON explain_results(order_id, row_seq)",
    "CREATE INDEX IF NOT EXISTS idx_submission_order ON submissions(order_id)",
    "CREATE INDEX IF NOT EXISTS idx_submission_user ON submissions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_order_status ON work_orders(status)",
    "CREATE INDEX IF NOT EXISTS idx_chunk_doc ON knowledge_chunks(doc_id, chunk_index)",
]


def db_exists() -> bool:
    """数据库文件是否已存在（启动时用于判断是否需要自动初始化）。"""
    return os.path.exists(config.DB_PATH)


@contextmanager
def get_conn():
    """获取连接：自动提交 / 异常回滚 / 关闭。"""
    parent = os.path.dirname(config.DB_PATH)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(reset: bool = False) -> None:
    """建表。reset=True 时先删表重建（清空全部数据）。"""
    with get_conn() as conn:
        if reset:
            for table in reversed(TABLE_ORDER):
                conn.execute("DROP TABLE IF EXISTS %s" % table)
        for stmt in DDL_STATEMENTS:
            conn.execute(stmt)


def query_all(conn, sql: str, args=()) -> list:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def query_one(conn, sql: str, args=()):
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row is not None else None


def execute(conn, sql: str, args=()):
    return conn.execute(sql, args)