"""Lightweight SQLite persistence layer for Project Sentinel recovery state.

Uses Python's stdlib sqlite3 (zero extra runtime dependencies) so approval,
rejection, execution, and verification transitions survive server restarts.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


def get_db_path() -> str:
    return os.environ.get("SENTINEL_DB_PATH", str(Path(__file__).resolve().parent / "sentinel_state.db"))


@contextmanager
def _connect(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    target = db_path or get_db_path()
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(seed_actions: list[dict[str, Any]], db_path: str | None = None) -> None:
    """Create schema if absent and seed initial recovery actions once."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS recovery_actions (
                id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        for act in seed_actions:
            conn.execute(
                """
                INSERT OR IGNORE INTO recovery_actions (id, payload_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (act["id"], json.dumps(act), act.get("createdAt", "")),
            )
        conn.commit()


def list_recovery_actions(db_path: str | None = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        rows = conn.execute("SELECT payload_json FROM recovery_actions ORDER BY id").fetchall()
    return [json.loads(row["payload_json"]) for row in rows]


def get_recovery_action(action_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT payload_json FROM recovery_actions WHERE id = ?", (action_id,)
        ).fetchone()
    return json.loads(row["payload_json"]) if row else None


def save_recovery_action(action: dict[str, Any], updated_at: str, db_path: str | None = None) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO recovery_actions (id, payload_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at = excluded.updated_at
            """,
            (action["id"], json.dumps(action), updated_at),
        )
        conn.commit()
    return action
