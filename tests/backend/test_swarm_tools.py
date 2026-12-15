"""backend/tools/swarm_tools.py — görev tahtası, mesajlaşma, delegasyon ve rol matrisi testleri."""
from unittest.mock import AsyncMock

import pytest

from backend.agents.roles import AgentRole
from backend.tools import registry, swarm_tools


@pytest.fixture(autouse=True)
def _clean_registry():
    registry.unregister_all()
    yield
    registry.unregister_all()
    swarm_tools.set_engine(None)


# ── create_task / update_task ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_task_unknown_agent():
    result = await swarm_tools.create_task("bilinmeyen_rol", "başlık")
    assert not result.ok
    assert result.exit_code == 400


@pytest.mark.asyncio
async def test_create_task_calls_db(monkeypatch):
    create_mock = AsyncMock(return_value="task-123")
    monkeypatch.setattr(swarm_tools.db, "create_task", create_mock)
    result = await swarm_tools.create_task("h1", "yeni görev", {"x": 1})
    assert result.ok
    assert result.output == "task-123"
    create_mock.assert_awaited_once_with("h1", "yeni görev", {"x": 1})


@pytest.mark.asyncio
async def test_update_task_invalid_status():
    result = await swarm_tools.update_task("task-1", "tamamlanmis")
    assert not result.ok
    assert result.exit_code == 400


@pytest.mark.asyncio
async def test_update_task_valid_status(monkeypatch):
    update_mock = AsyncMock()
    monkeypatch.setattr(swarm_tools.db, "update_task", update_mock)
    result = await swarm_tools.update_task("task-1", "done", "ok")
    assert result.ok
    update_mock.assert_awaited_once_with("task-1", "done", "ok")


# ── delegate_to_agent ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delegate_to_agent_unknown_role():
    result = await swarm_tools.delegate_to_agent("yok_boyle_rol", "merhaba")
    assert not result.ok
    assert result.exit_code == 400


@pytest.mark.asyncio
async def test_delegate_to_agent_no_engine():
    swarm_tools.set_engine(None)
    result = await swarm_tools.delegate_to_agent("h1", "merhaba")
    assert not result.ok


@pytest.mark.asyncio
async def test_delegate_to_agent_dispatches_via_engine():
    fake_engine = AsyncMock()
    fake_engine.dispatch = AsyncMock(return_value="yanıt metni")
    swarm_tools.set_engine(fake_engine)
    result = await swarm_tools.delegate_to_agent("h1", "şunu yap")
    assert result.ok
    assert result.output == "yanıt metni"
    fake_engine.dispatch.assert_awaited_once_with(AgentRole.H1, "şunu yap")


@pytest.mark.asyncio
async def test_delegate_to_agent_propagates_engine_error():
    fake_engine = AsyncMock()
    fake_engine.dispatch = AsyncMock(side_effect=RuntimeError("vLLM çöktü"))
    swarm_tools.set_engine(fake_engine)
    result = await swarm_tools.delegate_to_agent("h1", "şunu yap")
    assert not result.ok
    assert "vLLM çöktü" in result.output


@pytest.mark.asyncio
async def test_delegate_to_agent_timeout_reports_504():
    """engine.dispatch() DISPATCH_TIMEOUT'u aşarsa delegate_to_agent asılı kalmadan
    temiz bir 504 ToolResult döner (bkz. backend.agents.engine.DISPATCH_TIMEOUT)."""
    fake_engine = AsyncMock()
    fake_engine.dispatch = AsyncMock(side_effect=TimeoutError())
    swarm_tools.set_engine(fake_engine)
    result = await swarm_tools.delegate_to_agent("h1", "şunu yap")
    assert not result.ok
    assert result.exit_code == 504


# ── send_agent_message / read_agent_inbox ──────────────────────────────────

@pytest.mark.asyncio
async def test_send_agent_message_unknown_roles():
    result = await swarm_tools.send_agent_message("yok", "h1", "merhaba")
    assert not result.ok
    result2 = await swarm_tools.send_agent_message("h1", "yok", "merhaba")
    assert not result2.ok


@pytest.mark.asyncio
async def test_send_agent_message_ok(monkeypatch):
    send_mock = AsyncMock()
    monkeypatch.setattr(swarm_tools.db, "send_message", send_mock)
    result = await swarm_tools.send_agent_message("h1", "kalite_kontrol", "PR hazır")
    assert result.ok
    send_mock.assert_awaited_once_with("h1", "kalite_kontrol", "PR hazır")


@pytest.mark.asyncio
async def test_read_agent_inbox_empty(monkeypatch):
    monkeypatch.setattr(swarm_tools.db, "get_pending_messages", AsyncMock(return_value=[]))
    result = await swarm_tools.read_agent_inbox("h1")
    assert result.ok
    assert "boş" in result.output.lower()


@pytest.mark.asyncio
async def test_read_agent_inbox_formats_messages(monkeypatch):
    monkeypatch.setattr(
        swarm_tools.db,
        "get_pending_messages",
        AsyncMock(return_value=[{"from_agent": "h1", "to_agent": "kalite_kontrol", "content": "bak"}]),
    )
    result = await swarm_tools.read_agent_inbox("kalite_kontrol")
    assert result.ok
    assert "h1 -> kalite_kontrol" in result.output
    assert "bak" in result.output


@pytest.mark.asyncio
async def test_read_agent_inbox_unknown_role():
    result = await swarm_tools.read_agent_inbox("yok_boyle_rol")
    assert not result.ok


# ── request_qa_review ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_request_qa_review_updates_and_messages(monkeypatch):
    update_mock = AsyncMock()
    send_mock = AsyncMock()
    monkeypatch.setattr(swarm_tools.db, "update_task", update_mock)
    monkeypatch.setattr(swarm_tools.db, "send_message", send_mock)

    result = await swarm_tools.request_qa_review("task-9", "h2", "SSRF düzeltmesi hazır")

    assert result.ok
    update_mock.assert_awaited_once_with("task-9", "review", "SSRF düzeltmesi hazır")
    send_mock.assert_awaited_once_with("h2", "kalite_kontrol", "QA incelemesi istendi — görev task-9: SSRF düzeltmesi hazır")


@pytest.mark.asyncio
async def test_request_qa_review_unknown_from_agent():
    result = await swarm_tools.request_qa_review("task-9", "yok_boyle_rol", "özet")
    assert not result.ok


# ── register_tools: rol matrisi ─────────────────────────────────────────────

def test_register_tools_adds_all_six():
    swarm_tools.register_tools()
    expected = {
        "create_task", "update_task", "delegate_to_agent",
        "send_agent_message", "read_agent_inbox", "request_qa_review",
    }
    assert expected <= set(registry.TOOL_REGISTRY)


def test_register_tools_full_access_roles():
    swarm_tools.register_tools()
    for role in (AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4, AgentRole.GM):
        names = {s["function"]["name"] for s in registry.tools_for_role(role)}
        assert names == {
            "create_task", "update_task", "delegate_to_agent",
            "send_agent_message", "read_agent_inbox", "request_qa_review",
        }


def test_register_tools_kk_restricted_to_update_and_qa():
    swarm_tools.register_tools()
    names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.KK)}
    assert names == {"update_task", "request_qa_review"}


def test_register_tools_pr_merge_restricted_to_update_task():
    swarm_tools.register_tools()
    names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.PR_MERGE)}
    assert names == {"update_task"}


def test_register_tools_debugger_and_researcher_messaging_only():
    swarm_tools.register_tools()
    for role in (AgentRole.DEBUGGER, AgentRole.RESEARCHER):
        names = {s["function"]["name"] for s in registry.tools_for_role(role)}
        assert names == {"send_agent_message", "read_agent_inbox"}


@pytest.mark.asyncio
async def test_dispatch_tool_call_denies_kk_create_task():
    swarm_tools.register_tools()
    result = await registry.dispatch_tool_call(AgentRole.KK, "create_task", {"agent": "h1", "title": "x"})
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_dispatch_tool_call_denies_pr_merge_delegate():
    swarm_tools.register_tools()
    result = await registry.dispatch_tool_call(AgentRole.PR_MERGE, "delegate_to_agent", {"agent": "h1", "prompt": "x"})
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_dispatch_tool_call_allows_kk_request_qa_review(monkeypatch):
    swarm_tools.register_tools()
    monkeypatch.setattr(swarm_tools.db, "update_task", AsyncMock())
    monkeypatch.setattr(swarm_tools.db, "send_message", AsyncMock())
    result = await registry.dispatch_tool_call(
        AgentRole.KK, "request_qa_review", {"task_id": "t1", "from_agent": "kalite_kontrol", "summary": "incelendi"}
    )
    assert result.ok
