"""Ajan motoru unit testleri — mock LLM ile."""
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
