"""Ajan motoru unit testleri — mock LLM ile."""
import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.agents.engine import AgentRunner, LLMClient, SwarmEngine, worktree_root_for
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
        with pytest.raises(engine_module.MaxToolIterationsError) as exc_info:
            await runner.run_task("task-3", "sonsuz döngü dene")

        assert str(engine_module.MAX_TOOL_ITERATIONS) in str(exc_info.value)
        assert mock_llm.chat.await_count == engine_module.MAX_TOOL_ITERATIONS
        assert runner.status == "idle"


@pytest.mark.asyncio
async def test_run_task_does_not_trim_history_mid_task():
    """Mert'in "boşta kimse kalmasın" turunda bulunan risk: tek bir görev
    birden çok tool_call içeren birkaç iterasyonla MAX_HISTORY_MESSAGES=24'ü
    görev TAMAMLANMADAN aşarsa, _trim_history() görev ortasında çağrılmamalı
    — yoksa modelin birkaç adım önceki bir tool sonucunu (ör. okuduğu bir
    dosya) unutması riski oluşur. Kesme sadece YENİ bir görev başladığında
    (önceki görevlerin geçmişini sınırlamak için) uygulanmalı."""
    from backend.agents import engine as engine_module
    from backend.tools.sandbox import ToolResult

    def _tool_calls_batch(iteration: int, n: int) -> list[dict]:
        return [
            {
                "id": f"call_{iteration}_{i}",
                "type": "function",
                "function": {"name": "read_file", "arguments": "{}"},
            }
            for i in range(n)
        ]

    # 4 iterasyon x 5 tool_call = 1 (user) + 4*(1 assistant + 5 tool) = 25
    # mesaj — MAX_HISTORY_MESSAGES (24)'ü aşıyor, ama MAX_TOOL_ITERATIONS
    # (8)'e ulaşmadan 5. iterasyonda normal biter.
    responses = [
        {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": _tool_calls_batch(i, 5),
        }}]}
        for i in range(4)
    ]
    responses.append({"choices": [{"message": {
        "role": "assistant", "content": "Bitti.", "tool_calls": None,
    }}]})
    mock_llm = MagicMock()
    mock_llm.chat = AsyncMock(side_effect=responses)

    with patch("backend.db.database.aiosqlite.connect") as mock_conn, \
         patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "ok")
         )):
        mock_conn.return_value = await _mock_db_patch()

        runner = AgentRunner(AgentRole.H1, mock_llm)
        result = await runner.run_task("task-4", "çok adımlı görev")

    assert result == "Bitti."
    tool_call_ids = {m["tool_call_id"] for m in runner.history if m.get("role") == "tool"}
    # İlk iterasyonun tool sonucu (call_0_0) hâlâ history'de olmalı —
    # görev ortasında kesilmemiş olmalı.
    assert "call_0_0" in tool_call_ids
    assert len(runner.history) > engine_module.MAX_HISTORY_MESSAGES + 1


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


# ── LLMClient.stream_chat() — OpenAI/vLLM streaming tool_calls ayrıştırma ───

class _FakeStreamResponse:
    def __init__(self, lines: list[str]):
        self._lines = lines

    def raise_for_status(self) -> None:
        pass

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeStreamCtx:
    def __init__(self, lines: list[str]):
        self._resp = _FakeStreamResponse(lines)

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_stream_chat_yields_content_deltas():
    client = LLMClient("http://localhost:9999", model="m")
    lines = [
        'data: {"choices":[{"delta":{"content":"Mer"},"finish_reason":null}]}',
        'data: {"choices":[{"delta":{"content":"haba"},"finish_reason":null}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
        "data: [DONE]",
    ]
    client._client.stream = MagicMock(return_value=_FakeStreamCtx(lines))
    events = [e async for e in client.stream_chat([{"role": "user", "content": "hi"}])]
    assert events == [
        {"type": "content", "text": "Mer"},
        {"type": "content", "text": "haba"},
    ]
    await client.close()


@pytest.mark.asyncio
async def test_stream_chat_accumulates_tool_call_across_chunks():
    """vLLM bir tool_call'ı birden çok chunk'a bölebilir (id+name ilk chunk'ta,
    arguments parça parça) — hepsi index'e göre biriktirilip finish_reason
    'tool_calls' olunca tek bir olay olarak yield edilmeli."""
    client = LLMClient("http://localhost:9999", model="m")

    def _chunk(tool_call_delta: dict, finish_reason: str | None) -> str:
        payload = {"choices": [{"delta": {"tool_calls": [tool_call_delta]}, "finish_reason": finish_reason}]}
        return f"data: {json.dumps(payload)}"

    lines = [
        _chunk({"index": 0, "id": "call_1", "type": "function",
                "function": {"name": "read_file", "arguments": ""}}, None),
        _chunk({"index": 0, "function": {"arguments": '{"path": '}}, None),
        _chunk({"index": 0, "function": {"arguments": '"x.txt"}'}}, "tool_calls"),
        "data: [DONE]",
    ]
    client._client.stream = MagicMock(return_value=_FakeStreamCtx(lines))
    events = [e async for e in client.stream_chat([{"role": "user", "content": "x.txt oku"}])]
    assert len(events) == 1
    assert events[0]["type"] == "tool_calls"
    call = events[0]["tool_calls"][0]
    assert call["id"] == "call_1"
    assert call["function"]["name"] == "read_file"
    assert call["function"]["arguments"] == '{"path": "x.txt"}'
    await client.close()


# ── AgentRunner.stream_task() — streaming tool-calling döngüsü ─────────────

def _fake_stream_chat(event_batches: list[list[dict]]):
    """Her çağrıda sıradaki event listesini yield eden sahte LLMClient.stream_chat."""
    batches = iter(event_batches)

    async def _stream(messages, tools=None):
        for event in next(batches):
            yield event

    return _stream


@pytest.mark.asyncio
async def test_stream_task_streams_tool_call_notice_and_continues():
    from backend.tools.sandbox import ToolResult

    mock_llm = MagicMock()
    mock_llm.stream_chat = _fake_stream_chat([
        [
            {"type": "tool_calls", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "x.txt"}'},
            }]},
        ],
        [{"type": "content", "text": "Dosya okundu."}],
    ])

    with patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "dosya içeriği")
         )) as mock_dispatch:
        runner = AgentRunner(AgentRole.H1, mock_llm)
        chunks = [c async for c in runner.stream_task("x.txt dosyasını oku")]

    full = "".join(chunks)
    assert "[tool_call] read_file" in full
    assert "[tool_result] read_file: ok" in full
    assert "Dosya okundu." in full
    mock_dispatch.assert_awaited_once_with(
        AgentRole.H1, "read_file", {"path": "x.txt"}, worktree_root_for(AgentRole.H1)
    )
    assert runner.status == "idle"


@pytest.mark.asyncio
async def test_stream_task_respects_max_tool_iterations():
    always_tool_call = [{"type": "tool_calls", "tool_calls": [{
        "id": "call_x", "type": "function",
        "function": {"name": "read_file", "arguments": "{}"},
    }]}]
    from backend.tools.sandbox import ToolResult

    mock_llm = MagicMock()
    mock_llm.stream_chat = _fake_stream_chat([always_tool_call] * 20)

    with patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "ok")
         )):
        from backend.agents import engine as engine_module

        runner = AgentRunner(AgentRole.H1, mock_llm)
        chunks = []
        with pytest.raises(engine_module.MaxToolIterationsError) as exc_info:
            async for c in runner.stream_task("sonsuz döngü dene"):
                chunks.append(c)

    assert str(engine_module.MAX_TOOL_ITERATIONS) in str(exc_info.value)
    assert runner.status == "idle"


@pytest.mark.asyncio
async def test_stream_task_does_not_trim_history_mid_task():
    """`test_run_task_does_not_trim_history_mid_task` ile aynı regresyon,
    stream_task tarafı için."""
    from backend.agents import engine as engine_module
    from backend.tools.sandbox import ToolResult

    def _batch(iteration: int, n: int) -> list[dict]:
        return [{
            "type": "tool_calls",
            "tool_calls": [{
                "id": f"call_{iteration}_{i}", "type": "function",
                "function": {"name": "read_file", "arguments": "{}"},
            } for i in range(n)],
        }]

    batches = [_batch(i, 5) for i in range(4)]
    batches.append([{"type": "content", "text": "Bitti."}])

    mock_llm = MagicMock()
    mock_llm.stream_chat = _fake_stream_chat(batches)

    with patch("backend.agents.engine.tools_for_role", return_value=[{"type": "function"}]), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "ok")
         )):
        runner = AgentRunner(AgentRole.H1, mock_llm)
        chunks = [c async for c in runner.stream_task("çok adımlı görev")]

    assert "Bitti." in "".join(chunks)
    tool_call_ids = {m["tool_call_id"] for m in runner.history if m.get("role") == "tool"}
    assert "call_0_0" in tool_call_ids
    assert len(runner.history) > engine_module.MAX_HISTORY_MESSAGES + 1


# ── SwarmEngine.stream_dispatch() — aynı döngü/timeout koruması paylaşılmalı ─

@pytest.mark.asyncio
async def test_stream_dispatch_raises_on_delegation_cycle():
    """WebSocket girişi (stream_dispatch) de dispatch() ile aynı _delegation_guard'ı
    kullanmalı — Y2 bulgusu: önceden stream_dispatch bu korumadan geçmiyordu."""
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
                async for _ in engine.stream_dispatch(AgentRole.H1, "geri devret"):
                    pass
        finally:
            engine_module._delegation_chain.reset(token)
        await engine.close()


@pytest.mark.asyncio
async def test_stream_dispatch_times_out_instead_of_hanging_forever(monkeypatch):
    """run_task karşılığı stream_task hiç bitmezse stream_dispatch de
    DISPATCH_TIMEOUT'ta TimeoutError ile çıkmalı."""
    from backend.agents import engine as engine_module

    monkeypatch.setattr(engine_module, "DISPATCH_TIMEOUT", 0.05)
    mock_client = MagicMock()
    mock_client.close = AsyncMock()
    with patch("backend.agents.engine.LLMClient", return_value=mock_client), \
         patch("backend.db.database.aiosqlite.connect") as mock_conn:
        mock_conn.return_value = await _mock_db_patch()
        engine = SwarmEngine("http://localhost:8000", "test-model")

        async def _hang(prompt):
            await asyncio.sleep(10)
            yield "asla ulaşılmaz"

        engine.agents[AgentRole.H1].stream_task = _hang
        with pytest.raises(TimeoutError):
            async for _ in engine.stream_dispatch(AgentRole.H1, "yavaş görev"):
                pass
        assert engine_module._delegation_chain.get() == ()
        await engine.close()


# ── Fallback içerik ayrıştırıcı — hermes parser'ın kaçırdığı tool_calls ─────

def test_parse_fallback_tool_calls_from_tool_call_tag():
    from backend.agents.engine import _parse_fallback_tool_calls

    content = (
        'Dosyayı yazıyorum.\n<tool_call>\n'
        '{"name": "write_file", "arguments": {"path": "x.txt", "content": "hi"}}\n'
        '</tool_call>'
    )
    calls = _parse_fallback_tool_calls(content)
    assert calls is not None
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "write_file"
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "x.txt", "content": "hi"}


def test_parse_fallback_tool_calls_from_tools_tag():
    """Araştırmacı'nın gözlemlediği gerçek Qwen2.5-Coder çıktı formatı (<tools> etiketi)."""
    from backend.agents.engine import _parse_fallback_tool_calls

    content = '<tools>{"name": "read_file", "arguments": {"path": "a.py"}}</tools>'
    calls = _parse_fallback_tool_calls(content)
    assert calls is not None
    assert calls[0]["function"]["name"] == "read_file"


def test_parse_fallback_tool_calls_multiple_blocks():
    from backend.agents.engine import _parse_fallback_tool_calls

    content = (
        '<tool_call>{"name": "a", "arguments": {}}</tool_call>'
        '<tool_call>{"name": "b", "arguments": {"x": 1}}</tool_call>'
    )
    calls = _parse_fallback_tool_calls(content)
    assert [c["function"]["name"] for c in calls] == ["a", "b"]


def test_parse_fallback_tool_calls_none_when_no_block():
    from backend.agents.engine import _parse_fallback_tool_calls

    assert _parse_fallback_tool_calls("sıradan bir cevap, araç çağrısı yok") is None
    assert _parse_fallback_tool_calls(None) is None
    assert _parse_fallback_tool_calls("") is None


def test_strip_fallback_tool_call_json_removes_json():
    from backend.agents.engine import _strip_fallback_tool_call_json

    content = 'önce\n<tool_call>{"name": "a", "arguments": {}}</tool_call>\nsonra'
    stripped = _strip_fallback_tool_call_json(content)
    assert "<tool_call>" not in stripped
    assert '"name"' not in stripped
    assert "önce" in stripped and "sonra" in stripped


def test_parse_fallback_tool_calls_untagged_im_start_variant():
    """İkinci canlı A40 testinde görülen üçüncü format: hiçbir etiket yok,
    sadece `<|im_start|>` sonrası düz JSON — tag-bağımsız tarayıcı bunu da
    yakalamalı."""
    from backend.agents.engine import _parse_fallback_tool_calls

    content = '<|im_start|>\n{"name": "read_file", "arguments": {"path": "a.py"}}\n'
    calls = _parse_fallback_tool_calls(content)
    assert calls is not None
    assert calls[0]["function"]["name"] == "read_file"


def test_parse_fallback_tool_calls_filters_unknown_tool_names():
    """`known_tool_names` verildiğinde, rolün göremediği/alakasız bir isimle
    eşleşen JSON nesnesi (yanlış pozitif) elenmeli."""
    from backend.agents.engine import _parse_fallback_tool_calls

    content = '{"name": "unrelated_json_blob", "arguments": {}}'
    assert _parse_fallback_tool_calls(content, {"read_file", "write_file"}) is None

    content_known = '{"name": "read_file", "arguments": {"path": "a.py"}}'
    calls = _parse_fallback_tool_calls(content_known, {"read_file", "write_file"})
    assert calls is not None
    assert calls[0]["function"]["name"] == "read_file"


@pytest.mark.asyncio
async def test_run_task_uses_fallback_parser_when_native_tool_calls_empty():
    """Native tool_calls boş ama content'te <tools> bloğu varsa (hermes
    parser'ın kaçırdığı gerçek Qwen2.5-Coder senaryosu), fallback ayrıştırıcı
    devreye girip tool'u yine de doğru çalıştırmalı."""
    from backend.tools.sandbox import ToolResult

    mock_llm = MagicMock()
    mock_llm.chat = AsyncMock(side_effect=[
        {"choices": [{"message": {
            "role": "assistant",
            "content": '<tools>{"name": "read_file", "arguments": {"path": "x.txt"}}</tools>',
            "tool_calls": None,
        }}]},
        {"choices": [{"message": {"content": "Dosya okundu."}}]},
    ])

    with patch("backend.db.database.aiosqlite.connect") as mock_conn, \
         patch(
             "backend.agents.engine.tools_for_role",
             return_value=[{"type": "function", "function": {"name": "read_file"}}],
         ), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "dosya içeriği")
         )) as mock_dispatch:
        mock_conn.return_value = await _mock_db_patch()
        runner = AgentRunner(AgentRole.H1, mock_llm)
        result = await runner.run_task("task-fb", "x.txt dosyasını oku")

    assert result == "Dosya okundu."
    mock_dispatch.assert_awaited_once_with(AgentRole.H1, "read_file", {"path": "x.txt"}, worktree_root_for(AgentRole.H1))
    # History'deki assistant mesajında ham <tools> bloğu kalmamalı.
    assistant_msgs = [m for m in runner.history if m.get("role") == "assistant" and m.get("tool_calls")]
    assert len(assistant_msgs) == 1
    assert assistant_msgs[0]["content"] is None


@pytest.mark.asyncio
async def test_stream_task_uses_fallback_parser_when_native_tool_calls_empty():
    from backend.tools.sandbox import ToolResult

    mock_llm = MagicMock()
    mock_llm.stream_chat = _fake_stream_chat([
        [{"type": "content", "text": '<tools>{"name": "read_file", "arguments": {"path": "x.txt"}}</tools>'}],
        [{"type": "content", "text": "Dosya okundu."}],
    ])

    with patch(
             "backend.agents.engine.tools_for_role",
             return_value=[{"type": "function", "function": {"name": "read_file"}}],
         ), \
         patch("backend.agents.engine.dispatch_tool_call", new=AsyncMock(
             return_value=ToolResult(True, "dosya içeriği")
         )) as mock_dispatch:
        runner = AgentRunner(AgentRole.H1, mock_llm)
        chunks = [c async for c in runner.stream_task("x.txt dosyasını oku")]

    full = "".join(chunks)
    assert "[tool_call] read_file" in full
    assert "Dosya okundu." in full
    mock_dispatch.assert_awaited_once_with(AgentRole.H1, "read_file", {"path": "x.txt"}, worktree_root_for(AgentRole.H1))


class TestCleanHistoryMode:
    """FAZ 3 — "Sıfır Şişme / Geçmişsiz Temiz Depolama": RAM geçmişi ~20-30
    mesajla sınırlı, "yeni konu" sinyaliyle açıkça temizlenebilir olmalı."""

    def test_default_max_history_messages_within_20_30_range(self):
        from backend.agents import engine as engine_module

        assert 20 <= engine_module.MAX_HISTORY_MESSAGES <= 30

    @pytest.mark.asyncio
    async def test_reset_history_clears_everything_but_system_prompt(self):
        mock_llm = MagicMock()
        runner = AgentRunner(AgentRole.H1, mock_llm)
        runner.history = [
            {"role": "system", "content": runner._system_prompt()},
            {"role": "user", "content": "eski mesaj"},
            {"role": "assistant", "content": "eski cevap"},
        ]
        await runner.reset_history()
        assert runner.history == [{"role": "system", "content": runner._system_prompt()}]

    @pytest.mark.asyncio
    async def test_reset_history_waits_for_running_task_lock(self):
        """reset_history, çalışan bir görevin kilidini bekler — görev bitmeden
        history'nin altından çekilmesi yok."""
        mock_llm = MagicMock()
        runner = AgentRunner(AgentRole.H1, mock_llm)
        runner.history.append({"role": "user", "content": "ekli mesaj"})

        async def _hold_lock():
            async with runner._lock:
                await asyncio.sleep(0.05)

        hold_task = asyncio.create_task(_hold_lock())
        await asyncio.sleep(0.01)  # kilidin alındığından emin ol
        await runner.reset_history()
        await hold_task
        assert runner.history == [{"role": "system", "content": runner._system_prompt()}]

    @pytest.mark.asyncio
    async def test_swarm_engine_reset_agent_resets_only_that_role(self):
        engine = SwarmEngine.__new__(SwarmEngine)
        engine.llm = MagicMock()
        engine.agents = {
            AgentRole.H1: AgentRunner(AgentRole.H1, engine.llm),
            AgentRole.H2: AgentRunner(AgentRole.H2, engine.llm),
        }
        engine.agents[AgentRole.H1].history.append({"role": "user", "content": "h1 mesajı"})
        engine.agents[AgentRole.H2].history.append({"role": "user", "content": "h2 mesajı"})

        await engine.reset_agent(AgentRole.H1)

        assert len(engine.agents[AgentRole.H1].history) == 1
        assert len(engine.agents[AgentRole.H2].history) == 2

    @pytest.mark.asyncio
    async def test_swarm_engine_reset_all_agents_resets_every_role(self):
        engine = SwarmEngine.__new__(SwarmEngine)
        engine.llm = MagicMock()
        engine.agents = {role: AgentRunner(role, engine.llm) for role in AgentRole}
        for runner in engine.agents.values():
            runner.history.append({"role": "user", "content": "mesaj"})

        await engine.reset_all_agents()

        for runner in engine.agents.values():
            assert len(runner.history) == 1
            assert runner.history[0]["role"] == "system"

    def test_max_history_messages_configurable_via_env(self, monkeypatch):
        """MERT_SWARM_MAX_HISTORY_MESSAGES env değişkeniyle override edilebilmeli."""
        import importlib

        monkeypatch.setenv("MERT_SWARM_MAX_HISTORY_MESSAGES", "20")
        import backend.agents.engine as engine_module
        importlib.reload(engine_module)
        try:
            assert engine_module.MAX_HISTORY_MESSAGES == 20
        finally:
            monkeypatch.delenv("MERT_SWARM_MAX_HISTORY_MESSAGES", raising=False)
            importlib.reload(engine_module)


class TestModelSwitchSystemPrompt:
    """FAZ 4 — model-switch sonrası hermes few-shot eki sadece hermes aktifken
    kalmalı (Kural Uyumcu'nun canlı A40 bulgusu: Qwen3-Coder'ın native
    qwen3_coder parser'ı few-shot'la saptırılırsa tool_calls boş dönüyordu)."""

    def test_agent_runner_defaults_to_hermes_fewshot(self):
        mock_llm = MagicMock()
        runner = AgentRunner(AgentRole.H1, mock_llm)
        assert "<tool_call>" in runner.history[0]["content"]

    def test_agent_runner_omits_fewshot_for_qwen3_coder_parser(self):
        mock_llm = MagicMock()
        runner = AgentRunner(AgentRole.H1, mock_llm, tool_call_parser="qwen3_coder")
        assert "<tool_call>" not in runner.history[0]["content"]

    def test_set_tool_call_parser_updates_system_message_in_place(self):
        mock_llm = MagicMock()
        runner = AgentRunner(AgentRole.H1, mock_llm)
        runner.history.append({"role": "user", "content": "merhaba"})

        runner.set_tool_call_parser("qwen3_coder")

        assert "<tool_call>" not in runner.history[0]["content"]
        # Konuşma geçmişi korunmalı — sadece sistem mesajı güncellendi.
        assert runner.history[1] == {"role": "user", "content": "merhaba"}

    @pytest.mark.asyncio
    async def test_swarm_engine_set_active_model_propagates_parser_to_all_agents(self):
        engine = SwarmEngine.__new__(SwarmEngine)
        engine.llm = MagicMock()
        engine.active_tool_call_parser = "hermes"
        engine.agents = {role: AgentRunner(role, engine.llm) for role in AgentRole}

        engine.set_active_model("QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", "qwen3_coder")

        assert engine.llm.set_model.call_count == 1
        assert engine.active_tool_call_parser == "qwen3_coder"
        for role, runner in engine.agents.items():
            if AGENTS[role].allowed_tool_roles:
                assert "<tool_call>" not in runner.history[0]["content"], role

    def test_swarm_engine_set_active_model_without_parser_keeps_prompts_unchanged(self):
        engine = SwarmEngine.__new__(SwarmEngine)
        engine.llm = MagicMock()
        engine.active_tool_call_parser = "hermes"
        runner = AgentRunner(AgentRole.H1, engine.llm)
        engine.agents = {AgentRole.H1: runner}
        original_prompt = runner.history[0]["content"]

        engine.set_active_model("org/some-other-model")

        assert runner.history[0]["content"] == original_prompt
        assert engine.active_tool_call_parser == "hermes"

    @pytest.mark.asyncio
    async def test_stream_task_sees_updated_system_prompt_after_model_switch(self):
        """GM'in çapraz kontrol talebi: model-switch sonrası stream_task
        (WebSocket yolu), run_task gibi AYNI self.history'yi okuduğu için
        güncel tool_call_parser'ı da görmeli — ayrı bir kopya/gecikme yok."""
        mock_llm = MagicMock()
        seen_messages: list[list[dict]] = []

        async def _stream(messages, tools=None):
            seen_messages.append(messages)
            yield {"type": "content", "text": "ok"}

        mock_llm.stream_chat = _stream
        runner = AgentRunner(AgentRole.H1, mock_llm)  # varsayılan: hermes
        assert "<tool_call>" in runner.history[0]["content"]

        runner.set_tool_call_parser("qwen3_coder")  # model-switch'in yaptığı şey
        chunks = [c async for c in runner.stream_task("merhaba")]

        assert chunks == ["ok"]
        sent_system_prompt = seen_messages[0][0]["content"]
        assert "<tool_call>" not in sent_system_prompt
