"""Ajan motoru unit testleri — mock LLM ile."""
import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.agents.engine import AgentRunner, SwarmEngine, worktree_root_for
from backend.agents.roles import AGENTS, AgentRole


def test_all_12_agents_defined():
    """12 ajan tanımının tamamı mevcut olmalı."""
    assert len(AGENTS) == 12
    for role in AgentRole:
        assert role in AGENTS


def test_only_h_agents_can_write_code():
    """Sadece H1-H4 kod yazabilmeli."""
    code_writers = [r for r, d in AGENTS.items() if d.can_write_code]
    assert set(code_writers) == {AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4}


def test_only_pr_merge_can_merge():
    """Sadece PR Merge ajanı merge edebilmeli."""
    mergers = [r for r, d in AGENTS.items() if d.can_merge_pr]
    assert mergers == [AgentRole.PR_MERGE]


@pytest.mark.asyncio
async def test_swarm_status_snapshot():
    """Durum snapshot'ı doğru yapıda döndürülmeli."""
    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    with patch("backend.agents.engine.LLMClient", return_value=mock_client):
        engine = SwarmEngine("http://localhost:8000", "test-model")
        snapshot = engine.get_status_snapshot()
        assert "working" in snapshot
        assert "idle" in snapshot
        assert "review" in snapshot
        assert "waiting" in snapshot
        # Başlangıçta tüm ajanlar boşta
        assert len(snapshot["idle"]) == 12
        # Her ajan girdisi sandbox/worktree durumunu içermeli (masaüstü istemci için)
        h1_entry = next(e for e in snapshot["idle"] if e["role"] == "h1")
        assert h1_entry["sandboxed"] is True
        assert h1_entry["worktree_root"] == f"{os.environ.get('MERT_SWARM_WORKTREES_BASE', '/workspace/worktrees')}/h1"
        coordinator_entry = next(e for e in snapshot["idle"] if e["role"] == "koordinator")
        assert coordinator_entry["sandboxed"] is False
        assert coordinator_entry["worktree_root"] is None
        await engine.close()


def test_worktree_root_for_code_writers_only():
    for role in (AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4):
        root = worktree_root_for(role)
        assert root is not None
        assert root.endswith(f"/{AGENTS[role].worktree}")
    for role in (AgentRole.COORDINATOR, AgentRole.GM, AgentRole.KK):
        assert worktree_root_for(role) is None


def test_worktree_root_respects_env_override(monkeypatch):
    monkeypatch.setenv("MERT_SWARM_WORKTREES_BASE", "/custom/base")
    import importlib

    from backend.agents import engine as engine_module
    importlib.reload(engine_module)
    try:
        assert engine_module.worktree_root_for(AgentRole.H3) == "/custom/base/h3"
    finally:
        importlib.reload(engine_module)


@pytest.mark.asyncio
async def test_agent_runner_mock_llm():
    """Mock LLM ile ajan görev döngüsü."""
    mock_llm = MagicMock()
    mock_llm.chat = AsyncMock(return_value={
        "choices": [{"message": {"content": "Görev tamamlandı."}}]
    })

    with patch("backend.db.database.aiosqlite.connect") as mock_conn:
        mock_db = AsyncMock()
        mock_db.__aenter__ = AsyncMock(return_value=mock_db)
        mock_db.__aexit__ = AsyncMock(return_value=False)
        mock_db.execute = AsyncMock()
        mock_db.commit = AsyncMock()
        mock_conn.return_value = mock_db

        runner = AgentRunner(AgentRole.COORDINATOR, mock_llm)
        result = await runner.run_task("task-123", "Merhaba, ne yapıyorsun?")
        assert "tamamlandı" in result
        assert runner.status == "idle"


def test_trim_history_does_not_orphan_tool_messages(monkeypatch):
    """Kesim noktası bir tool-calling grubunun ortasına denk gelip grubu üreten
    assistant(tool_calls) mesajını atarsa, ardındaki yetim "tool" mesajları da
    düşürülmeli (aksi halde bir sonraki LLM çağrısında tool_call_id'si
    karşılıksız kalan geçersiz bir history oluşur)."""
    import backend.agents.engine as engine_module

    mock_llm = MagicMock()
    runner = AgentRunner(AgentRole.H1, mock_llm)
    runner.history = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "eski mesaj"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "sonuç 1"},
        {"role": "tool", "tool_call_id": "c2", "content": "sonuç 2"},
        {"role": "assistant", "content": "final"},
    ]
    # MAX_HISTORY_MESSAGES=2 -> suffix-slice son 2 mesajı alırdı:
    # [tool(c2), assistant(final)] — assistant(tool_calls) atılmış, tool(c2) yetim kalırdı.
    monkeypatch.setattr(engine_module, "MAX_HISTORY_MESSAGES", 2)
    runner._trim_history()
    roles = [m["role"] for m in runner.history]
    assert roles == ["system", "assistant"]
    assert runner.history[-1]["content"] == "final"


async def _mock_db_patch():
    """test_agent_runner_mock_llm'deki ile aynı db-mock context manager'ı üretir."""
    mock_db = AsyncMock()
    mock_db.__aenter__ = AsyncMock(return_value=mock_db)
    mock_db.__aexit__ = AsyncMock(return_value=False)
    mock_db.execute = AsyncMock()
    mock_db.commit = AsyncMock()
    return mock_db


@pytest.mark.asyncio
async def test_run_task_executes_tool_call_then_returns_final_reply():
    """LLM önce bir tool_call döner, sonucu history'e eklenip LLM'e tekrar sorulmalı."""
    from backend.tools.sandbox import ToolResult

    tool_call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "read_file", "arguments": '{"path": "x.txt"}'},
    }
    mock_llm = MagicMock()
    mock_llm.chat = AsyncMock(side_effect=[
        {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [tool_call],
        }}]},
        {"choices": [{"message": {"content": "Dosya okundu, görev bitti."}}]},
    ])

    with patch("backend.db.database.aiosqlite.connect") as mock_conn, \
         patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "dosya içeriği")
         )) as mock_dispatch:
        mock_conn.return_value = await _mock_db_patch()

        runner = AgentRunner(AgentRole.H1, mock_llm)
        result = await runner.run_task("task-1", "x.txt dosyasını oku")

        assert result == "Dosya okundu, görev bitti."
        assert mock_llm.chat.await_count == 2
        mock_dispatch.assert_awaited_once()
        call_args = mock_dispatch.await_args.args
        assert call_args[0] == AgentRole.H1
        assert call_args[1] == "read_file"
        assert call_args[2] == {"path": "x.txt"}
        # Tool sonucu "tool" rolüyle history'e eklenmiş olmalı.
        tool_messages = [m for m in runner.history if m.get("role") == "tool"]
        assert len(tool_messages) == 1
        assert json.loads(tool_messages[0]["content"]) == {"ok": True, "output": "dosya içeriği", "exit_code": 0}


@pytest.mark.asyncio
async def test_run_task_invalid_tool_arguments_json_reported_as_tool_error():
    """Bozuk JSON argümanı dispatch_tool_call'a hiç gitmeden 400 ToolResult'a dönüşmeli."""
    bad_call = {
        "id": "call_2",
        "type": "function",
        "function": {"name": "read_file", "arguments": "{not valid json"},
    }
    mock_llm = MagicMock()
    mock_llm.chat = AsyncMock(side_effect=[
        {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [bad_call],
        }}]},
        {"choices": [{"message": {"content": "Tamamdır."}}]},
    ])

    with patch("backend.db.database.aiosqlite.connect") as mock_conn, \
         patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock()) as mock_dispatch:
        mock_conn.return_value = await _mock_db_patch()

        runner = AgentRunner(AgentRole.H1, mock_llm)
        await runner.run_task("task-2", "bir şey yap")

        mock_dispatch.assert_not_awaited()
        tool_messages = [m for m in runner.history if m.get("role") == "tool"]
        assert json.loads(tool_messages[0]["content"])["exit_code"] == 400


@pytest.mark.asyncio
async def test_run_task_respects_max_tool_iterations():
    """Model sürekli tool_call üretirse MAX_TOOL_ITERATIONS'da durup hata döner (sonsuz döngü yok)."""
    from backend.agents import engine as engine_module
    from backend.tools.sandbox import ToolResult

    tool_call = {
        "id": "call_x",
        "type": "function",
        "function": {"name": "read_file", "arguments": "{}"},
    }
    always_tool_call = {"choices": [{"message": {
        "role": "assistant", "content": None, "tool_calls": [tool_call],
    }}]}
    mock_llm = MagicMock()
    mock_llm.chat = AsyncMock(return_value=always_tool_call)

    with patch("backend.db.database.aiosqlite.connect") as mock_conn, \
         patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "ok")
         )):
        mock_conn.return_value = await _mock_db_patch()

        runner = AgentRunner(AgentRole.H1, mock_llm)
        result = await runner.run_task("task-3", "sonsuz döngü dene")

        assert str(engine_module.MAX_TOOL_ITERATIONS) in result
        assert mock_llm.chat.await_count == engine_module.MAX_TOOL_ITERATIONS


# ── SwarmEngine.dispatch() — delegasyon döngüsü + zaman aşımı koruması ──────

@pytest.mark.asyncio
async def test_dispatch_raises_on_delegation_cycle():
    """A zaten aktif delegasyon zincirindeyken (ör. A->B devretmiş, B A'ya geri
    devrediyor) dispatch() kilitlenmeden ÖNCE DelegationCycleError fırlatmalı."""
    from backend.agents import engine as engine_module

    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    with patch("backend.agents.engine.LLMClient", return_value=mock_client), \
         patch("backend.db.database.aiosqlite.connect") as mock_conn:
        mock_conn.return_value = await _mock_db_patch()
        engine = SwarmEngine("http://localhost:8000", "test-model")

        token = engine_module._delegation_chain.set((AgentRole.H1, AgentRole.H2))
        try:
            with pytest.raises(engine_module.DelegationCycleError):
                await engine.dispatch(AgentRole.H1, "geri devret")
        finally:
            engine_module._delegation_chain.reset(token)
        await engine.close()


@pytest.mark.asyncio
async def test_dispatch_resets_chain_after_success():
    """Başarılı bir dispatch'ten sonra zincir boşa dönmeli (kalıcı sızıntı olmamalı)."""
    from backend.agents import engine as engine_module

    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    with patch("backend.agents.engine.LLMClient", return_value=mock_client), \
         patch("backend.db.database.aiosqlite.connect") as mock_conn:
        mock_conn.return_value = await _mock_db_patch()
        engine = SwarmEngine("http://localhost:8000", "test-model")
        engine.agents[AgentRole.H1].llm.chat = AsyncMock(return_value={
            "choices": [{"message": {"content": "tamam"}}]
        })
        await engine.dispatch(AgentRole.H1, "görev")
        assert engine_module._delegation_chain.get() == ()
        await engine.close()


@pytest.mark.asyncio
async def test_dispatch_times_out_instead_of_hanging_forever(monkeypatch):
    """run_task hiç dönmezse dispatch() DISPATCH_TIMEOUT'ta TimeoutError ile
    çıkmalı — delegate_to_agent zinciri asılı kalmamalı."""
    from backend.agents import engine as engine_module

    monkeypatch.setattr(engine_module, "DISPATCH_TIMEOUT", 0.05)
    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    with patch("backend.agents.engine.LLMClient", return_value=mock_client), \
         patch("backend.db.database.aiosqlite.connect") as mock_conn:
        mock_conn.return_value = await _mock_db_patch()
        engine = SwarmEngine("http://localhost:8000", "test-model")

        async def _hang(task_id, prompt):
            await asyncio.sleep(10)

        engine.agents[AgentRole.H1].run_task = _hang
        with pytest.raises(TimeoutError):
            await engine.dispatch(AgentRole.H1, "yavaş görev")
        # Zaman aşımından sonra da zincir temizlenmiş olmalı.
        assert engine_module._delegation_chain.get() == ()
        await engine.close()
