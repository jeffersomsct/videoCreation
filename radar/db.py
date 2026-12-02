from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS contents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,
    external_id     TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('video', 'hashtag', 'product')),
    title           TEXT NOT NULL DEFAULT '',
    product_name    TEXT NOT NULL DEFAULT '',
    product_key     TEXT NOT NULL DEFAULT '',
    category        TEXT NOT NULL DEFAULT '',
    url             TEXT NOT NULL DEFAULT '',
    published_at    TEXT,
    region          TEXT NOT NULL DEFAULT 'BR',
    price           REAL,
    commission      REAL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE (source, kind, external_id)
);

CREATE TABLE IF NOT EXISTS snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id      INTEGER NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    captured_at     TEXT NOT NULL,
    views           INTEGER NOT NULL DEFAULT 0 CHECK (views >= 0),
    likes           INTEGER NOT NULL DEFAULT 0 CHECK (likes >= 0),
    comments        INTEGER NOT NULL DEFAULT 0 CHECK (comments >= 0),
    shares          INTEGER NOT NULL DEFAULT 0 CHECK (shares >= 0),
    posts_count     INTEGER NOT NULL DEFAULT 0 CHECK (posts_count >= 0),
    UNIQUE (content_id, captured_at)
);

CREATE INDEX IF NOT EXISTS idx_contents_kind ON contents(kind);
CREATE INDEX IF NOT EXISTS idx_contents_product_key ON contents(product_key);
CREATE INDEX IF NOT EXISTS idx_snapshots_content_captured ON snapshots(content_id, captured_at);
"""


@contextmanager
def connect(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize(db_path: str | Path) -> None:
    with connect(db_path) as connection:
        connection.executescript(SCHEMA)
        connection.commit()
