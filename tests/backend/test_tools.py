"""Sandbox araçları unit testleri."""
from pathlib import Path

import pytest

from backend.tools.sandbox import list_files, read_file, run_command, write_file


@pytest.fixture
def tmp_worktree(tmp_path: Path) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hello')")
    (tmp_path / "README.md").write_text("# Test")
    return str(tmp_path)


@pytest.mark.asyncio
async def test_list_files_ok(tmp_worktree):
    result = await list_files(".", tmp_worktree)
    assert result.ok
    assert "src" in result.output


@pytest.mark.asyncio
async def test_list_files_path_traversal(tmp_worktree):
    result = await list_files("../../etc", tmp_worktree)
    assert not result.ok
    assert "reddedildi" in result.output


@pytest.mark.asyncio
async def test_read_file_ok(tmp_worktree):
    result = await read_file("README.md", tmp_worktree)
    assert result.ok
    assert "Test" in result.output


@pytest.mark.asyncio
async def test_read_file_not_found(tmp_worktree):
    result = await read_file("nonexistent.txt", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_write_file_atomic(tmp_worktree):
    result = await write_file("output.txt", "merhaba dünya", tmp_worktree)
    assert result.ok
    content = Path(tmp_worktree, "output.txt").read_text(encoding="utf-8")
    assert content == "merhaba dünya"
    # .tmp dosyası kalmamalı
    assert not Path(tmp_worktree, "output.txt.tmp").exists()


@pytest.mark.asyncio
async def test_write_file_path_traversal(tmp_worktree):
    result = await write_file("../../evil.txt", "hack", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_run_command_ok(tmp_worktree):
    result = await run_command(
        ["python", "-c", "print('exit0')"],
        cwd=tmp_worktree,
        worktree_root=tmp_worktree,
    )
    assert result.ok
    assert "exit0" in result.output


@pytest.mark.asyncio
async def test_run_command_timeout(tmp_worktree):
    result = await run_command(
        ["python", "-c", "import time; time.sleep(10)"],
        cwd=tmp_worktree,
        timeout=1,
        worktree_root=tmp_worktree,
    )
    assert not result.ok
    assert result.exit_code == 124


@pytest.mark.asyncio
async def test_list_files_sibling_dir_prefix_bypass(tmp_path):
    """worktree_root adını önek olarak paylaşan kardeş dizin reddedilmeli."""
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("gizli")
    result = await list_files(f"../{sibling.name}", str(root))
    assert not result.ok


@pytest.mark.asyncio
async def test_read_file_sibling_dir_prefix_bypass(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("gizli")
    result = await read_file(f"../{sibling.name}/secret.txt", str(root))
    assert not result.ok


@pytest.mark.asyncio
async def test_write_file_sibling_dir_prefix_bypass(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    result = await write_file(f"../{sibling.name}/hack.txt", "hack", str(root))
    assert not result.ok
    assert not (sibling / "hack.txt").exists()


@pytest.mark.asyncio
async def test_run_command_cwd_sibling_dir_prefix_bypass(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    result = await run_command(
        ["python", "-c", "print('leak')"],
        cwd=str(sibling),
        worktree_root=str(root),
    )
    assert not result.ok


@pytest.mark.asyncio
async def test_run_command_no_worktree_root(tmp_worktree):
    """worktree_root verilmediğinde cwd doğrulaması atlanır ama komut yine çalışır (bilinen, kabul edilmiş davranış)."""
    result = await run_command(
        ["python", "-c", "print('exit0')"],
        cwd=tmp_worktree,
    )
    assert result.ok
    assert "exit0" in result.output
