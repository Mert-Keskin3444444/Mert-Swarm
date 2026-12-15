"""backend/tools/local_exec_tools.py — WS korelasyonlu yerel PC köprüsü testleri."""
import json

import pytest

from backend.agents.roles import AgentRole
from backend.tools import local_exec_tools, registry


@pytest.fixture(autouse=True)
def _clean_state():
    registry.unregister_all()
    local_exec_tools.set_sender(None)
    local_exec_tools.set_client_checker(None)
    local_exec_tools._pending.clear()
    yield
    registry.unregister_all()
    local_exec_tools.set_sender(None)
    local_exec_tools.set_client_checker(None)
    local_exec_tools._pending.clear()


def test_register_tools_sets_up_registry():
    local_exec_tools.register_tools()
    for name in ("local_fs_read", "local_fs_write", "local_fs_delete", "local_run_command"):
        assert name in registry.TOOL_REGISTRY
        spec = registry.TOOL_REGISTRY[name]
        assert not spec.requires_worktree
        assert spec.passes_role
        assert AgentRole.Y2 not in spec.allowed_roles
        assert AgentRole.KK not in spec.allowed_roles
        assert AgentRole.COORDINATOR in spec.allowed_roles
        assert AgentRole.H1 in spec.allowed_roles


@pytest.mark.asyncio
async def test_local_fs_read_without_sender_fails_cleanly():
    result = await local_exec_tools.local_fs_read("C:\\Users\\mert\\Desktop\\x.txt", role="h1")
    assert not result.ok
    assert result.exit_code == 503


@pytest.mark.asyncio
async def test_local_fs_write_sends_request_and_waits_for_matching_result():
    sent: list[dict] = []

    async def fake_sender(message: dict) -> None:
        sent.append(message)
        # Masaüstü istemcinin gerçek yanıtını simüle et — aynı id ile.
        local_exec_tools.resolve_result({
            "type": "local_exec_result", "id": message["id"], "ok": True, "data": {"bytes_written": 5},
        })

    local_exec_tools.set_sender(fake_sender)
    result = await local_exec_tools.local_fs_write("C:\\Users\\mert\\Desktop\\x.txt", "merha", role="h2")

    assert result.ok
    assert json.loads(result.output) == {"bytes_written": 5}
    assert len(sent) == 1
    assert sent[0]["op"] == "fs_write"
    assert sent[0]["path"] == "C:\\Users\\mert\\Desktop\\x.txt"
    # İçerik asla düz metin olarak gönderilmez — base64.
    assert sent[0]["content_b64"] == "bWVyaGE="
    assert "content" not in sent[0]


@pytest.mark.asyncio
async def test_local_run_command_propagates_remote_error():
    async def fake_sender(message: dict) -> None:
        local_exec_tools.resolve_result({
            "type": "local_exec_result", "id": message["id"], "ok": False,
            "error": "Windows sistem dizinine erişim engellendi.",
        })

    local_exec_tools.set_sender(fake_sender)
    result = await local_exec_tools.local_run_command("dir", cwd="C:\\Windows", role="h3")

    assert not result.ok
    assert "sistem dizinine" in result.output
    assert result.exit_code == 502


@pytest.mark.asyncio
async def test_local_exec_times_out_when_no_result_arrives(monkeypatch):
    monkeypatch.setattr(local_exec_tools, "LOCAL_EXEC_TIMEOUT", 0.05)

    async def fake_sender(_message: dict) -> None:
        pass  # istemci hiç yanıt vermiyor

    local_exec_tools.set_sender(fake_sender)
    result = await local_exec_tools.local_fs_delete("C:\\Users\\mert\\Desktop\\x.txt", role="h4")

    assert not result.ok
    assert result.exit_code == 504
    # Zaman aşımından sonra bekleyen future temizlenmiş olmalı (sızıntı yok).
    assert not local_exec_tools._pending


@pytest.mark.asyncio
async def test_local_exec_fails_fast_when_no_client_connected():
    """`_sender` lifespan'da HER ZAMAN set edilir (bağlı istemci olsun olmasın) —
    `set_client_checker` olmadan bu durum LOCAL_EXEC_TIMEOUT dolana kadar fark
    edilmezdi. Burada istemci bağlı değilken anında (timeout beklemeden) 503
    dönmesi doğrulanıyor."""
    sent: list[dict] = []

    async def fake_sender(message: dict) -> None:
        sent.append(message)  # broadcast() 0 istemciye "gönderir", hiçbir yanıt gelmez

    local_exec_tools.set_sender(fake_sender)
    local_exec_tools.set_client_checker(lambda: False)

    result = await local_exec_tools.local_fs_read("C:\\x.txt", role="h1")

    assert not result.ok
    assert result.exit_code == 503
    assert not sent  # istek hiç gönderilmedi, zaman aşımı beklenmedi
    assert not local_exec_tools._pending


@pytest.mark.asyncio
async def test_local_exec_proceeds_when_client_checker_says_connected():
    async def fake_sender(message: dict) -> None:
        local_exec_tools.resolve_result({"id": message["id"], "ok": True, "data": {}})

    local_exec_tools.set_sender(fake_sender)
    local_exec_tools.set_client_checker(lambda: True)

    result = await local_exec_tools.local_fs_read("C:\\x.txt", role="h1")
    assert result.ok


@pytest.mark.asyncio
async def test_cancel_all_pending_resolves_futures_immediately_as_failure():
    """app.py'nin `/ws` finally bloğu, son istemci de koparsa bunu çağırır —
    bekleyen istekler LOCAL_EXEC_TIMEOUT (120sn) yerine hemen başarısız olmalı."""
    async def fake_sender(_message: dict) -> None:
        pass  # istemci hiç yanıt vermiyor (bağlantı koptu)

    local_exec_tools.set_sender(fake_sender)

    import asyncio
    task = asyncio.ensure_future(local_exec_tools.local_run_command("dir", role="h1"))
    await asyncio.sleep(0)  # task'ın _send_and_wait içinde future'ı kaydetmesine izin ver

    assert len(local_exec_tools._pending) == 1
    cancelled = local_exec_tools.cancel_all_pending("Masaüstü istemci bağlantısı kesildi.")
    assert cancelled == 1

    result = await task
    assert not result.ok
    assert "bağlantısı kesildi" in result.output
    assert not local_exec_tools._pending


def test_cancel_all_pending_returns_zero_when_nothing_pending():
    assert local_exec_tools.cancel_all_pending() == 0


def test_resolve_result_unknown_id_returns_false():
    assert local_exec_tools.resolve_result({"id": "yok-boyle-id", "ok": True}) is False


@pytest.mark.asyncio
async def test_resolve_result_ignores_second_call_for_same_id():
    async def fake_sender(message: dict) -> None:
        assert local_exec_tools.resolve_result({"id": message["id"], "ok": True, "data": {}})
        # Aynı id'ye ikinci bir çözüm denemesi artık False dönmeli (future zaten done).
        assert local_exec_tools.resolve_result({"id": message["id"], "ok": True, "data": {}}) is False

    local_exec_tools.set_sender(fake_sender)
    result = await local_exec_tools.local_fs_read("C:\\x.txt", role="h1")
    assert result.ok


@pytest.mark.asyncio
async def test_audit_log_written_without_leaking_file_content(tmp_path, monkeypatch):
    audit_path = tmp_path / "local_exec_audit.log"
    monkeypatch.setattr(local_exec_tools, "_AUDIT_LOG", audit_path)

    async def fake_sender(message: dict) -> None:
        local_exec_tools.resolve_result({"id": message["id"], "ok": True, "data": {}})

    local_exec_tools.set_sender(fake_sender)
    await local_exec_tools.local_fs_write("C:\\Users\\mert\\Desktop\\gizli.txt", "cok-gizli-icerik", role="h2")

    log_text = audit_path.read_text(encoding="utf-8")
    assert "h2" in log_text
    assert "fs_write" in log_text
    assert "gizli.txt" in log_text
    assert "cok-gizli-icerik" not in log_text


@pytest.mark.asyncio
async def test_dispatch_tool_call_injects_role_and_no_worktree(monkeypatch):
    """dispatch_tool_call -> passes_role=True + requires_worktree=False
    entegrasyonu: worktree_root asla handler'a geçmez, role her zaman geçer."""
    local_exec_tools.register_tools()

    seen: dict = {}

    async def fake_sender(message: dict) -> None:
        seen["message"] = message
        local_exec_tools.resolve_result({"id": message["id"], "ok": True, "data": {}})

    local_exec_tools.set_sender(fake_sender)
    result = await registry.dispatch_tool_call(
        AgentRole.H1, "local_fs_read", {"path": "C:\\x.txt"}, worktree_root="/workspace/worktrees/h1",
    )
    assert result.ok
    assert seen["message"]["path"] == "C:\\x.txt"


@pytest.mark.asyncio
async def test_dispatch_tool_call_rejects_non_coding_roles():
    local_exec_tools.register_tools()
    result = await registry.dispatch_tool_call(AgentRole.Y2, "local_run_command", {"command": "dir"})
    assert not result.ok
    assert result.exit_code == 403
