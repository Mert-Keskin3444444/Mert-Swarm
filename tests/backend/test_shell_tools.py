"""shell_tools unit testleri: kilitli run_command, servis yaşam döngüsü, BuildSlot."""
import asyncio
from pathlib import Path

import pytest

from backend.tools.shell_tools import (
    BuildSlot,
    find_free_port,
    read_service_logs,
    register_tools,
    run_command,
    service_status,
    start_service,
    stop_service,
)


@pytest.fixture
def worktree(tmp_path: Path) -> str:
    return str(tmp_path)


@pytest.fixture
def clean_registry():
    from backend.tools import registry

    registry.unregister_all()
    yield registry
    registry.unregister_all()


@pytest.mark.asyncio
async def test_run_command_ok(worktree):
    result = await run_command(["python3", "-c", "print('exit0')"], cwd=worktree, worktree_root=worktree)
    assert result.ok
    assert "exit0" in result.output


@pytest.mark.asyncio
async def test_run_command_timeout(worktree):
    result = await run_command(
        ["python3", "-c", "import time; time.sleep(10)"],
        cwd=worktree,
        worktree_root=worktree,
        timeout=1,
    )
    assert not result.ok
    assert result.exit_code == 124


@pytest.mark.asyncio
async def test_run_command_cwd_outside_worktree_rejected(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    result = await run_command(["python3", "-c", "print('leak')"], cwd=str(sibling), worktree_root=str(root))
    assert not result.ok
    assert "worktree dışı" in result.output


@pytest.mark.asyncio
async def test_run_command_relative_cwd_resolved_against_worktree_root(tmp_path):
    # H1 bulgusu (2026-12-15): göreli cwd önceden server process'inin kendi
    # cwd'sine göre çözülüyordu, worktree_root'a göre değil — bu yüzden
    # öngörülemezdi. Artık worktree_root'a göre çözülmeli.
    root = tmp_path / "work"
    (root / "sub").mkdir(parents=True)
    result = await run_command(["pwd"], cwd="sub", worktree_root=str(root))
    assert result.ok
    assert result.output.strip() == str((root / "sub").resolve())


@pytest.mark.asyncio
async def test_run_command_relative_cwd_escaping_worktree_rejected(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (tmp_path / "work-evil").mkdir()
    result = await run_command(["pwd"], cwd="../work-evil", worktree_root=str(root))
    assert not result.ok
    assert "worktree dışı" in result.output


@pytest.mark.asyncio
async def test_start_service_relative_cwd_resolved_against_worktree_root(tmp_path):
    root = tmp_path / "work"
    (root / "sub").mkdir(parents=True)
    result = await start_service(
        "cwd-check",
        [
            "python3", "-c",
            "import os, pathlib, time; pathlib.Path('cwd.txt').write_text(os.getcwd()); time.sleep(5)",
        ],
        cwd="sub",
        worktree_root=str(root),
    )
    assert result.ok
    await asyncio.sleep(0.3)
    assert (root / "sub" / "cwd.txt").read_text() == str((root / "sub").resolve())
    await stop_service("cwd-check", worktree_root=str(root))


@pytest.mark.asyncio
async def test_service_lifecycle_with_port(worktree):
    port = find_free_port()
    start = await start_service(
        "web",
        ["python3", "-m", "http.server", str(port), "--bind", "127.0.0.1"],
        cwd=worktree,
        worktree_root=worktree,
        port=port,
        startup_timeout=15,
    )
    assert start.ok, start.output

    status = await service_status("web", worktree)
    assert status.ok

    again = await start_service(
        "web", ["python3", "-m", "http.server", str(port)], cwd=worktree, worktree_root=worktree
    )
    assert not again.ok
    assert "zaten çalışıyor" in again.output

    logs = await read_service_logs("web", worktree)
    assert logs.ok

    stop = await stop_service("web", worktree)
    assert stop.ok

    status_after = await service_status("web", worktree)
    assert not status_after.ok


@pytest.mark.asyncio
async def test_service_lifecycle_without_port(worktree):
    start = await start_service(
        "sleeper", ["python3", "-c", "import time; time.sleep(30)"], cwd=worktree, worktree_root=worktree
    )
    assert start.ok, start.output
    stop = await stop_service("sleeper", worktree)
    assert stop.ok


@pytest.mark.asyncio
async def test_stop_service_unknown_name(worktree):
    result = await stop_service("yok-boyle-bir-sey", worktree)
    assert not result.ok


def _write_ghost_meta(worktree: str, name: str) -> None:
    import json
    from pathlib import Path

    svc_dir = Path(worktree) / ".swarm_runtime" / "services" / name
    svc_dir.mkdir(parents=True)
    (svc_dir / "meta.json").write_text(json.dumps({"pid": None, "port": None, "cmd": []}))


@pytest.mark.asyncio
async def test_service_status_survives_corrupted_pid(worktree):
    """meta.json'da pid eksik/None ise (bozuk/eski şema) _pid_alive artık
    TypeError fırlatıp çökmek yerine 'ölü' sayıp orphan kaydı temizliyor."""
    _write_ghost_meta(worktree, "ghost-status")
    status = await service_status("ghost-status", worktree)
    assert not status.ok
    assert "orphan" in status.output


@pytest.mark.asyncio
async def test_stop_service_survives_corrupted_pid(worktree):
    _write_ghost_meta(worktree, "ghost-stop")
    stop = await stop_service("ghost-stop", worktree)
    assert stop.ok
    assert "zaten durmuş" in stop.output


@pytest.mark.asyncio
async def test_read_service_logs_unknown_name(worktree):
    result = await read_service_logs("yok-boyle-bir-sey", worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_start_service_crash_reported(worktree):
    result = await start_service(
        "crasher", ["python3", "-c", "import sys; sys.exit(1)"], cwd=worktree, worktree_root=worktree
    )
    assert not result.ok
    assert "başlatılamadı" in result.output


@pytest.mark.asyncio
async def test_build_slot_limits_concurrency(tmp_path):
    root = str(tmp_path)
    order: list[str] = []

    async def worker(label: str):
        async with BuildSlot(root, max_concurrent=1, timeout=10, poll_interval=0.05):
            order.append(f"{label}-start")
            await asyncio.sleep(0.3)
            order.append(f"{label}-end")

    await asyncio.gather(worker("a"), worker("b"))

    # Tek slot olduğundan ikinci worker, birincisi bitmeden başlayamamalı.
    assert order in (["a-start", "a-end", "b-start", "b-end"], ["b-start", "b-end", "a-start", "a-end"])


@pytest.mark.asyncio
async def test_build_slot_timeout(tmp_path):
    root = str(tmp_path)

    async def hold():
        async with BuildSlot(root, max_concurrent=1, timeout=10, poll_interval=0.05):
            await asyncio.sleep(1.0)

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0.1)
    with pytest.raises(TimeoutError):
        async with BuildSlot(root, max_concurrent=1, timeout=0.3, poll_interval=0.05):
            pass
    await holder


def test_find_free_port_is_bindable():
    import socket

    port = find_free_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))


def test_register_tools_populates_registry(clean_registry):
    register_tools()
    assert set(clean_registry.TOOL_REGISTRY) == {
        "run_command", "start_service", "stop_service", "read_service_logs", "service_status",
        "find_free_port",
    }


def test_register_tools_restricts_mutating_ops_to_coder_roles(clean_registry):
    from backend.agents.roles import AgentRole

    register_tools()
    run_command_spec = clean_registry.TOOL_REGISTRY["run_command"]
    assert AgentRole.H4 in run_command_spec.allowed_roles
    assert AgentRole.KK not in run_command_spec.allowed_roles
    assert AgentRole.RESEARCHER not in run_command_spec.allowed_roles

    # Denetim rolleri sadece salt-okunur log/status görebilir.
    logs_spec = clean_registry.TOOL_REGISTRY["read_service_logs"]
    assert AgentRole.KK in logs_spec.allowed_roles
    assert AgentRole.KK not in clean_registry.TOOL_REGISTRY["start_service"].allowed_roles


@pytest.mark.asyncio
async def test_dispatch_run_command_injects_worktree_root(clean_registry, worktree):
    from backend.agents.roles import AgentRole

    register_tools()
    result = await clean_registry.dispatch_tool_call(
        AgentRole.H4, "run_command", {"cmd": ["python3", "-c", "print('ok')"], "cwd": worktree},
        worktree_root=worktree,
    )
    assert result.ok
    assert "ok" in result.output


@pytest.mark.asyncio
async def test_dispatch_rejects_unauthorized_role(clean_registry, worktree):
    from backend.agents.roles import AgentRole

    register_tools()
    result = await clean_registry.dispatch_tool_call(
        AgentRole.KK, "run_command", {"cmd": ["echo", "hi"], "cwd": worktree}, worktree_root=worktree
    )
    assert not result.ok
    assert "Yetki reddedildi" in result.output


# ── Y1 takip bulgusu: find_free_port + BuildSlot fiilen kullanılmıyordu ────

def test_register_tools_find_free_port_requires_no_worktree(clean_registry):
    register_tools()
    spec = clean_registry.TOOL_REGISTRY["find_free_port"]
    assert spec.requires_worktree is False


@pytest.mark.asyncio
async def test_dispatch_find_free_port(clean_registry):
    from backend.agents.roles import AgentRole

    register_tools()
    result = await clean_registry.dispatch_tool_call(AgentRole.H4, "find_free_port", {})
    assert result.ok
    assert int(result.output) > 0


@pytest.mark.asyncio
async def test_run_command_heavy_uses_shared_build_slot_across_worktrees(tmp_path):
    """İki farklı worktree (ör. h1/h3) BuildSlot'u worktree_root'un ORTAK
    üst dizininde paylaşmalı, böylece heavy=True komutlar gerçekten
    sıraya girsin."""
    base = tmp_path / "worktrees"
    wt_a = base / "h1"
    wt_b = base / "h3"
    wt_a.mkdir(parents=True)
    wt_b.mkdir(parents=True)
    order: list[str] = []

    async def heavy_cmd(label: str, wt: Path):
        result = await run_command(
            ["python3", "-c", "import time; time.sleep(0.3)"],
            cwd=str(wt),
            worktree_root=str(wt),
            heavy=True,
        )
        order.append(label)
        return result

    # BuildSlot max_concurrent varsayılanı 2 olduğundan iki eşzamanlı heavy
    # çağrı birbirini engellemez ama AYNI kilit dizinini (base) kullanmalı.
    lock_dir = base / ".swarm_runtime" / "locks" / "build"
    results = await asyncio.gather(heavy_cmd("a", wt_a), heavy_cmd("b", wt_b))
    assert all(r.ok for r in results)
    assert lock_dir.exists()
    assert set(order) == {"a", "b"}


@pytest.mark.asyncio
async def test_run_command_not_heavy_skips_build_slot(worktree):
    result = await run_command(
        ["python3", "-c", "print('ok')"], cwd=worktree, worktree_root=worktree, heavy=False,
    )
    assert result.ok
    lock_dir = Path(worktree).parent / ".swarm_runtime" / "locks" / "build"
    assert not lock_dir.exists()
