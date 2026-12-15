#!/usr/bin/env python3
"""FAZ 3 — "Sıfır Şişme / Geçmişsiz Temiz Depolama": pod kapanmadan hemen
önce (durdur.sh'nin sonunda) çalışır ve diskte artık gerek kalmayan şeyleri
temizler:

  1. Her __pycache__ dizini (ana repo + tüm ajan worktree'leri altında).
  2. `.swarm_runtime/` altındaki log dosyaları (vllm.log, service.log) —
     süreçler durdur.sh tarafından zaten öldürüldükten SONRA çalıştırılmalı,
     aksi halde hâlâ yazılan bir log dosyası silinebilir.
  3. Artık `git worktree list`de görünmeyen, diskte kalmış yetim worktree
     dizinleri (`git worktree prune` + kalıntı dizinlerin kendisi).

Sadece stdlib kullanır (RunPod'da ekstra bağımlılık kurulumu gerekmesin diye).
Hiçbir zaman `.git` dizinine veya worktrees_base/workspace dışına dokunmaz.

Kullanım:
    python3 runpod/cleanup.py [--workspace /workspace/mert-swarm]
                               [--worktrees-base /workspace/worktrees]
                               [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_WORKSPACE = os.getenv("MERT_SWARM_WORKSPACE", "/workspace/mert-swarm")
DEFAULT_WORKTREES_BASE = os.getenv("MERT_SWARM_WORKTREES_BASE", "/workspace/worktrees")


def remove_pycache_dirs(root: Path, dry_run: bool = False) -> list[Path]:
    """root altındaki her `__pycache__` dizinini siler. Silinenlerin listesini döner."""
    if not root.exists():
        return []
    removed = []
    for path in root.rglob("__pycache__"):
        if path.is_dir():
            removed.append(path)
            if not dry_run:
                shutil.rmtree(path, ignore_errors=True)
    return removed


def remove_runtime_logs(root: Path, dry_run: bool = False) -> list[Path]:
    """root altındaki `.swarm_runtime` dizinlerinde biriken log dosyalarını siler.

    DİKKAT: süreçler zaten durdurulmuş olmalı (durdur.sh sırasını korur) —
    aksi halde hâlâ yazılmakta olan bir log dosyası silinmiş olur.
    """
    if not root.exists():
        return []
    removed = []
    for runtime_dir in root.rglob(".swarm_runtime"):
        if not runtime_dir.is_dir():
            continue
        for log_file in runtime_dir.rglob("*.log"):
            if log_file.is_file():
                removed.append(log_file)
                if not dry_run:
                    log_file.unlink(missing_ok=True)
    return removed


def prune_git_worktrees(repo_root: Path, dry_run: bool = False) -> str:
    """`git worktree prune` çalıştırır — silinmiş worktree dizinlerinin artık
    repo_root/.git/worktrees altında kalan idari kayıtlarını temizler."""
    if not (repo_root / ".git").exists():
        return "atlandı: git deposu değil"
    cmd = ["git", "-C", str(repo_root), "worktree", "prune", "-v"]
    if dry_run:
        cmd.append("--dry-run")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        return (result.stdout + result.stderr).strip() or "(değişiklik yok)"
    except (OSError, subprocess.SubprocessError) as e:
        return f"hata: {e}"


def _registered_worktree_paths(repo_root: Path) -> set[Path]:
    """`git worktree list --porcelain` çıktısından kayıtlı worktree yollarını çıkarır."""
    if not (repo_root / ".git").exists():
        return set()
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    paths = set()
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            paths.add(Path(line[len("worktree "):]).resolve())
    return paths


def remove_orphan_worktree_dirs(
    repo_root: Path, worktrees_base: Path, dry_run: bool = False
) -> list[Path]:
    """worktrees_base altında duran ama `git worktree list`de artık kayıtlı
    olmayan (ör. worktree silinmiş ama dizin diskte kalmış) yetim dizinleri siler.

    Güvenlik: worktrees_base, repo_root'un kendisiyse veya onu içeren bir üst
    dizinse işlem yapılmaz. Aksi halde worktrees_base.iterdir() repo_root'un
    kendisini (ve/veya onun yanındaki, git worktree olmayan tamamen alakasız
    dizinleri — ör. yanlışlıkla worktrees_base=/workspace verilirse tools/,
    llm/ vb.) "kayıtsız" sayıp silebilirdi.
    """
    if not worktrees_base.exists() or not worktrees_base.is_dir():
        return []
    repo_root_r = repo_root.resolve()
    worktrees_base_r = worktrees_base.resolve()
    if repo_root_r == worktrees_base_r or worktrees_base_r in repo_root_r.parents:
        return []
    registered = _registered_worktree_paths(repo_root)
    removed = []
    for child in worktrees_base.iterdir():
        if not child.is_dir():
            continue
        if child.resolve() in registered:
            continue
        removed.append(child)
        if not dry_run:
            shutil.rmtree(child, ignore_errors=True)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE)
    parser.add_argument("--worktrees-base", default=DEFAULT_WORKTREES_BASE)
    parser.add_argument("--dry-run", action="store_true", help="Sadece ne silineceğini yazdır.")
    args = parser.parse_args(argv)

    workspace = Path(args.workspace)
    worktrees_base = Path(args.worktrees_base)

    pycache = remove_pycache_dirs(workspace, args.dry_run)
    pycache += remove_pycache_dirs(worktrees_base, args.dry_run)
    logs = remove_runtime_logs(workspace, args.dry_run)
    logs += remove_runtime_logs(worktrees_base, args.dry_run)
    prune_output = prune_git_worktrees(workspace, args.dry_run)
    orphans = remove_orphan_worktree_dirs(workspace, worktrees_base, args.dry_run)

    prefix = "[dry-run] " if args.dry_run else ""
    print(f"{prefix}__pycache__ silindi: {len(pycache)}")
    print(f"{prefix}log dosyası silindi: {len(logs)}")
    print(f"{prefix}git worktree prune: {prune_output}")
    print(f"{prefix}yetim worktree dizini silindi: {len(orphans)}")
    for d in orphans:
        print(f"  - {d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
