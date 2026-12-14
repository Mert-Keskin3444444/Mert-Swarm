"""Ajan motoru unit testleri — mock LLM ile."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.agents.engine import AgentRunner, SwarmEngine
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
        await engine.close()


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
