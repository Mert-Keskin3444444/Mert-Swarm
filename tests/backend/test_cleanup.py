"""runpod/cleanup.py unit testleri — FAZ 3 (Sıfır Şişme) disk temizliği.

cleanup.py bir pakete ait değil (runpod/ dizininde, çalıştırılabilir bir
script) — bu yüzden importlib ile dosya yolundan yüklenir.
"""
import importlib.util
import subprocess
from pathlib import Path

import pytest

_CLEANUP_PATH = Path(__file__).parent.parent.parent / "runpod" / "cleanup.py"
_spec = importlib.util.spec_from_file_location("runpod_cleanup", _CLEANUP_PATH)
cleanup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cleanup)


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@t.com"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "t"], check=True)
    (path / "README.md").write_text("x")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "init"], check=True)


# --- remove_pycache_dirs ---


def test_remove_pycache_dirs_removes_all(tmp_path):
    (tmp_path / "a" / "__pycache__").mkdir(parents=True)
    (tmp_path / "a" / "__pycache__" / "x.pyc").write_text("x")
    (tmp_path / "b" / "c" / "__pycache__").mkdir(parents=True)

    removed = cleanup.remove_pycache_dirs(tmp_path)

    assert len(removed) == 2
    assert not (tmp_path / "a" / "__pycache__").exists()
    assert not (tmp_path / "b" / "c" / "__pycache__").exists()


def test_remove_pycache_dirs_dry_run_does_not_delete(tmp_path):
    (tmp_path / "__pycache__").mkdir()

    removed = cleanup.remove_pycache_dirs(tmp_path, dry_run=True)

    assert len(removed) == 1
    assert (tmp_path / "__pycache__").exists()


def test_remove_pycache_dirs_missing_root_returns_empty(tmp_path):
    assert cleanup.remove_pycache_dirs(tmp_path / "nope") == []


# --- remove_runtime_logs ---


def test_remove_runtime_logs_removes_log_files(tmp_path):
    runtime = tmp_path / ".swarm_runtime"
    runtime.mkdir()
    (runtime / "vllm.log").write_text("log")
    svc = runtime / "services" / "api"
    svc.mkdir(parents=True)
    (svc / "service.log").write_text("log")
    (svc / "meta.json").write_text("{}")  # log olmayan dosyaya dokunulmamalı

    removed = cleanup.remove_runtime_logs(tmp_path)

    assert len(removed) == 2
    assert not (runtime / "vllm.log").exists()
    assert not (svc / "service.log").exists()
    assert (svc / "meta.json").exists()


def test_remove_runtime_logs_dry_run_does_not_delete(tmp_path):
    runtime = tmp_path / ".swarm_runtime"
    runtime.mkdir()
    (runtime / "vllm.log").write_text("log")

    removed = cleanup.remove_runtime_logs(tmp_path, dry_run=True)

    assert len(removed) == 1
    assert (runtime / "vllm.log").exists()


# --- git worktree prune / orphan dirs ---


def test_prune_git_worktrees_non_repo_is_skipped(tmp_path):
    result = cleanup.prune_git_worktrees(tmp_path)
    assert "atlandı" in result


@pytest.mark.skipif(
    subprocess.run(["which", "git"], capture_output=True, check=False).returncode != 0,
    reason="git bulunamadı",
)
def test_remove_orphan_worktree_dirs_removes_unregistered_only(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    worktrees_base = tmp_path / "worktrees"
    worktrees_base.mkdir()

    # Gerçek, kayıtlı bir worktree.
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "h1", str(worktrees_base / "h1")],
        check=True,
    )
    # Diskte kalmış ama git'e hiç kayıtlı olmamış yetim dizin.
    orphan = worktrees_base / "orphan"
    orphan.mkdir()
    (orphan / "leftover.txt").write_text("x")

    removed = cleanup.remove_orphan_worktree_dirs(repo, worktrees_base)

    assert orphan in removed
    assert not orphan.exists()
    assert (worktrees_base / "h1").exists()  # kayıtlı worktree'ye dokunulmadı


def test_remove_orphan_worktree_dirs_missing_base_returns_empty(tmp_path):
    assert cleanup.remove_orphan_worktree_dirs(tmp_path, tmp_path / "nope") == []


def test_remove_orphan_worktree_dirs_refuses_when_base_equals_repo_root(tmp_path):
    """Güvenlik: worktrees_base == repo_root ise hiçbir şey silinmemeli
    (repo'nun kendi içeriğini "yetim" sanıp silme riski)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()  # git worktree olmayan, alakalı bir içerik

    removed = cleanup.remove_orphan_worktree_dirs(repo, repo)

    assert removed == []
    assert (repo / "src").exists()


def test_remove_orphan_worktree_dirs_refuses_when_base_is_ancestor_of_repo_root(tmp_path):
    """Güvenlik: worktrees_base repo_root'u içeren bir üst dizinse (ör.
    yanlışlıkla /workspace verilmesi) hiçbir şey silinmemeli — aksi halde
    repo'nun yanındaki tamamen alakasız dizinler "yetim" sanılıp silinirdi."""
    workspace = tmp_path / "workspace"
    repo = workspace / "mert-swarm"
    repo.mkdir(parents=True)
    unrelated = workspace / "tools"  # git worktree'yle hiç ilgisi olmayan dizin
    unrelated.mkdir()

    removed = cleanup.remove_orphan_worktree_dirs(repo, workspace)

    assert removed == []
    assert unrelated.exists()


def test_main_dry_run_runs_without_error(tmp_path, capsys):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    worktrees_base = tmp_path / "worktrees"
    worktrees_base.mkdir()

    exit_code = cleanup.main([
        "--workspace", str(workspace),
        "--worktrees-base", str(worktrees_base),
        "--dry-run",
    ])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "dry-run" in out
