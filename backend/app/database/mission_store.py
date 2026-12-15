import json
import sqlite3
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parent / "missions.db"


def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS missions (
                id TEXT PRIMARY KEY,
                task TEXT NOT NULL,
                status TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        connection.commit()


def save_mission(mission: dict[str, Any]) -> None:
    with get_connection() as connection:
        connection.execute("""
            INSERT OR REPLACE INTO missions
            (id, task, status, plan_json, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            mission["id"],
            mission["task"],
            mission["status"],
            json.dumps(mission, ensure_ascii=False),
            mission["created_at"],
        ))
        connection.commit()


def get_mission(mission_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT plan_json FROM missions WHERE id = ?",
            (mission_id,)
        ).fetchone()

    if row is None:
        return None

    return json.loads(row["plan_json"])


def list_missions() -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT plan_json FROM missions
            ORDER BY created_at DESC
        """).fetchall()

    return [json.loads(row["plan_json"]) for row in rows]


def update_mission(mission_id: str, mission: dict[str, Any]) -> bool:
    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE missions
            SET task = ?, status = ?, plan_json = ?, created_at = ?
            WHERE id = ?
        """, (
            mission["task"],
            mission["status"],
            json.dumps(mission, ensure_ascii=False),
            mission["created_at"],
            mission_id,
        ))
        connection.commit()

    return cursor.rowcount > 0
