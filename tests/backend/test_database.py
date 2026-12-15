"""backend/db/database.py unit testleri — SQLite görev tahtası + mesaj kuyruğu."""
import pytest

from backend.db import database


@pytest.fixture(autouse=True)
def isolate_db(tmp_path, monkeypatch):
    """Her test ayrı bir sqlite dosyası kullanır (gerçek db'yi kirletmez)."""
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test_swarm.db")
    yield


@pytest.mark.asyncio
async def test_create_and_update_task():
    await database.init_db()
    task_id = await database.create_task("h1", "test görevi", payload={"x": 1})
    assert task_id

    await database.update_task(task_id, "done", result={"ok": True})
    # update_task'ın gerçekten etki ettiğini doğrulamak için doğrudan sorgulanır.
    db = await database.get_db()
    try:
        cursor = await db.execute("SELECT status, result FROM tasks WHERE id=?", (task_id,))
        row = await cursor.fetchone()
    finally:
        await db.close()
    assert row["status"] == "done"
    assert row["result"] == '{"ok": true}'


@pytest.mark.asyncio
async def test_send_and_get_pending_messages_returns_dicts_and_marks_read():
    """Regresyon: get_pending_messages, row_factory ayarlanmadığı için
    `r["id"]`'de ve `dict(r)`'de TypeError ile çöküyordu (hiçbir test
    gerçek bir DB'ye karşı çalıştırmıyordu — her yerde mock'lanmıştı)."""
    await database.init_db()
    await database.send_message("h1", "h2", "merhaba")
    await database.send_message("h1", "h2", "ikinci mesaj")
    await database.send_message("h3", "h4", "başka bir ajana")

    messages = await database.get_pending_messages("h2")
    assert len(messages) == 2
    assert all(isinstance(m, dict) for m in messages)
    assert [m["content"] for m in messages] == ["merhaba", "ikinci mesaj"]
    assert all(m["from_agent"] == "h1" for m in messages)

    # İkinci çağrı: mesajlar artık read=1 olduğu için boş dönmeli.
    again = await database.get_pending_messages("h2")
    assert again == []


@pytest.mark.asyncio
async def test_get_pending_messages_empty_when_none():
    await database.init_db()
    assert await database.get_pending_messages("h1") == []
