"""Ajan hafızası ve sembol indeksi — SQLite + FTS5.

- save_memory / search_memory: serbest metin notları, tam metin arama ile.
- list_decisions: kind='decision' olarak kaydedilmiş notların listesi.
- find_symbol: worktree içindeki .py dosyalarını tarayıp (class/def) sembol
  adıyla eşleşenleri tam metin arama ile döner.

Sembol taraması yalnızca verilen worktree_root altında rglob ile yapılır;
kullanıcıdan gelen bir yol parametresi dosya sistemine geçirilmediği için
ayrıca path-traversal kontrolüne gerek yoktur.
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

import aiosqlite

from backend.tools.sandbox import ToolResult

DB_PATH = Path(__file__).parent.parent / "db" / "agent_memory.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent       TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'note',
    content     TEXT NOT NULL,
    created_at  REAL NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content, content='memories', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TABLE IF NOT EXISTS symbols (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    file        TEXT NOT NULL,
    line        INTEGER NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
    name, content='symbols', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS symbols_ai AFTER INSERT ON symbols BEGIN
    INSERT INTO symbols_fts(rowid, name) VALUES (new.id, new.name);
END;
"""

_SYMBOL_RE = re.compile(r"^\s*(class|def)\s+(\w+)")


def _fts_escape(query: str) -> str:
    """FTS5 MATCH sözdizimini bozabilecek karakterleri kaçırmak için çift tırnağa alır."""
    return '"' + query.replace('"', '""') + '"'


async def _open_db() -> aiosqlite.Connection:
    """Bağlantıyı açar, şemayı (idempotent) uygular ve Row factory ayarlar."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.executescript(SCHEMA)
    await db.commit()
    return db


async def save_memory(agent: str, content: str, kind: str = "note") -> ToolResult:
    """Bir notu kalıcı hafızaya kaydeder (FTS5 ile otomatik indekslenir)."""
    db = await _open_db()
    try:
        now = time.time()
        await db.execute(
            "INSERT INTO memories (agent, kind, content, created_at) VALUES (?,?,?,?)",
            (agent, kind, content, now),
        )
        await db.commit()
        return ToolResult(True, "Kaydedildi.")
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
    finally:
        await db.close()


def get_recent_lessons_sync(limit: int = 6) -> str:
    """Kalıcı hafızadan en son kind='lesson' derslerini senkron okur (prompt enjeksiyonu için)."""
    if not DB_PATH.exists():
        return ""
    conn = None
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=1.0)
        cur = conn.execute(
            "SELECT agent, content FROM memories WHERE kind = 'lesson' ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        rows = cur.fetchall()
        if not rows:
            return ""
        return "\n".join(f"- [{agent}] {content}" for agent, content in rows)
    except Exception:  # noqa: BLE001
        return ""
    finally:
        if conn is not None:
            conn.close()


async def search_memory(query: str, limit: int = 20) -> ToolResult:
    """Hafızada tam metin arama (FTS5 MATCH) yapar, en alakalı sonuçları döner."""
    db = await _open_db()
    try:
        async with db.execute(
            """
            SELECT m.agent, m.kind, m.content, m.created_at
            FROM memories_fts f
            JOIN memories m ON m.id = f.rowid
            WHERE memories_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (_fts_escape(query), limit),
        ) as cursor:
            rows = await cursor.fetchall()
        lines = [f"[{r['kind']}/{r['agent']}] {r['content']}" for r in rows]
        return ToolResult(True, "\n".join(lines))
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
    finally:
        await db.close()


async def list_decisions(limit: int = 50) -> ToolResult:
    """kind='decision' olarak kaydedilmiş notları en yeniden eskiye listeler."""
    db = await _open_db()
    try:
        async with db.execute(
            "SELECT agent, content, created_at FROM memories "
            "WHERE kind='decision' ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
        lines = [f"[{r['agent']}] {r['content']}" for r in rows]
        return ToolResult(True, "\n".join(lines))
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
    finally:
        await db.close()


async def _index_symbols(worktree_root: str, db: aiosqlite.Connection) -> None:
    """worktree_root altındaki .py dosyalarını tarayıp symbols tablosunu yeniden kurar."""
    root = Path(worktree_root).resolve()
    await db.execute("DELETE FROM symbols")
    await db.execute("INSERT INTO symbols_fts(symbols_fts) VALUES ('rebuild')")
    if not root.exists():
        await db.commit()
        return
    for f in root.rglob("*.py"):
        if not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = str(f.relative_to(root))
        for lineno, line in enumerate(text.splitlines(), start=1):
            m = _SYMBOL_RE.match(line)
            if m:
                await db.execute(
                    "INSERT INTO symbols (name, kind, file, line) VALUES (?,?,?,?)",
                    (m.group(2), m.group(1), rel, lineno),
                )
    await db.commit()


async def find_symbol(name: str, worktree_root: str) -> ToolResult:
    """worktree içindeki class/def tanımlarını tarar ve verilen sembol adıyla eşleşenleri döner."""
    db = await _open_db()
    try:
        await _index_symbols(worktree_root, db)
        async with db.execute(
            """
            SELECT s.name, s.kind, s.file, s.line
            FROM symbols_fts f
            JOIN symbols s ON s.id = f.rowid
            WHERE symbols_fts MATCH ?
            ORDER BY s.file, s.line
            """,
            (_fts_escape(name),),
        ) as cursor:
            rows = await cursor.fetchall()
        lines = [f"{r['file']}:{r['line']} {r['kind']} {r['name']}" for r in rows]
        return ToolResult(True, "\n".join(lines))
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
    finally:
        await db.close()


def register_tools() -> None:
    """memory_tools fonksiyonlarını merkezi registry'ye kaydeder.

    `save_memory` (yazma) H1-H4 + yönetim rolleri (GM/Y1/Y2/Koordinatör) ile
    birlikte Araştırmacı'ya da açıktır (Y2 mimari notu: "Araştırmacı ->
    yazma, kararları kaydet"). Salt-okunur fonksiyonlar (search_memory/
    list_decisions/find_symbol) memory_tools'a erişimi olan her role açıktır
    (KK/Hata Ayıklayıcı dahil, denetim amaçlı okur).

    `find_symbol` tek `requires_worktree=True` fonksiyondur (worktree içindeki
    .py dosyalarını tarar); diğerleri worktree'den bağımsızdır.
    """
    from backend.agents.roles import AGENTS, AgentRole
    from backend.tools.registry import ToolSpec, register

    module_roles = frozenset(
        role for role, defn in AGENTS.items() if "memory_tools" in defn.allowed_tool_roles
    )
    write_roles = frozenset({
        AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4,
        AgentRole.GM, AgentRole.Y1, AgentRole.Y2, AgentRole.COORDINATOR,
        AgentRole.RESEARCHER,
    }) & module_roles

    register(ToolSpec(
        name="save_memory",
        openai_schema={
            "type": "function",
            "function": {
                "name": "save_memory",
                "description": "Bir notu kalıcı hafızaya kaydeder (tam metin arama ile indekslenir).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent": {"type": "string"},
                        "content": {"type": "string"},
                        "kind": {"type": "string", "default": "note"},
                    },
                    "required": ["agent", "content"],
                },
            },
        },
        handler=save_memory,
        allowed_roles=write_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="search_memory",
        openai_schema={
            "type": "function",
            "function": {
                "name": "search_memory",
                "description": "Hafızada tam metin arama yapar, en alakalı sonuçları döner.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "default": 20},
                    },
                    "required": ["query"],
                },
            },
        },
        handler=search_memory,
        allowed_roles=module_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="list_decisions",
        openai_schema={
            "type": "function",
            "function": {
                "name": "list_decisions",
                "description": "kind='decision' olarak kaydedilmiş notları en yeniden eskiye listeler.",
                "parameters": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "default": 50}},
                    "required": [],
                },
            },
        },
        handler=list_decisions,
        allowed_roles=module_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="find_symbol",
        openai_schema={
            "type": "function",
            "function": {
                "name": "find_symbol",
                "description": "Worktree içindeki class/def tanımlarını tarar, verilen sembol adıyla eşleşenleri döner.",
                "parameters": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                },
            },
        },
        handler=find_symbol,
        allowed_roles=module_roles,
    ))
