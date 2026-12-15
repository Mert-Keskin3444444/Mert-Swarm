"""SQLite görev tahtası ve mesaj kuyruğu."""
import json
import time
from pathlib import Path
from typing import Any

import aiosqlite

DB_PATH = Path(__file__).parent / "swarm.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id          TEXT PRIMARY KEY,
    agent       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    title       TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT '{}',
    result      TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    from_agent  TEXT NOT NULL,
    to_agent    TEXT NOT NULL,
    content     TEXT NOT NULL,
    read        INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    pinned      INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id     TEXT NOT NULL REFERENCES conversations(id),
    role        TEXT NOT NULL,
    content     TEXT NOT NULL,
    agent       TEXT,
    created_at  REAL NOT NULL
);
"""


async def get_db() -> aiosqlite.Connection:
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    return db


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()


async def create_task(agent: str, title: str, payload: dict | None = None) -> str:
    import uuid
    task_id = str(uuid.uuid4())
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO tasks (id, agent, title, payload, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (task_id, agent, title, json.dumps(payload or {}), now, now),
        )
        await db.commit()
    return task_id


async def update_task(task_id: str, status: str, result: Any = None):
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE tasks SET status=?, result=?, updated_at=? WHERE id=?",
            (status, json.dumps(result) if result is not None else None, now, task_id),
        )
        await db.commit()


async def send_message(from_agent: str, to_agent: str, content: str):
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO messages (from_agent, to_agent, content, created_at) VALUES (?,?,?,?)",
            (from_agent, to_agent, content, now),
        )
        await db.commit()


async def get_pending_messages(agent: str) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM messages WHERE to_agent=? AND read=0 ORDER BY created_at",
            (agent,),
        ) as cursor:
            rows = await cursor.fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            placeholders = ",".join("?" * len(ids))
            await db.execute(
                f"UPDATE messages SET read=1 WHERE id IN ({placeholders})", ids
            )
            await db.commit()
    return [dict(r) for r in rows]
