"""Sandbox korumalı araçlar — ajan başına izole çalıştırma."""
import asyncio
from pathlib import Path


def _is_within(target: Path, root: Path) -> bool:
    """target, root'un kendisi ya da gerçek bir alt yolu mu (prefix-bypass yok)."""
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


class ToolResult:
    def __init__(self, ok: bool, output: str, exit_code: int = 0):
        self.ok = ok
        self.output = output
        self.exit_code = exit_code

    def to_dict(self) -> dict:
        return {"ok": self.ok, "output": self.output, "exit_code": self.exit_code}


async def list_files(path: str, worktree_root: str) -> ToolResult:
    """Güvenli dosya listeleme — worktree dışına çıkamaz."""
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return ToolResult(False, "Erişim reddedildi: worktree dışı yol.", 1)
    if not target.exists():
        return ToolResult(False, f"Yol bulunamadı: {path}", 1)
    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name))
    lines = [f"{'d' if e.is_dir() else 'f'} {e.name}" for e in entries]
    return ToolResult(True, "\n".join(lines))


async def read_file(path: str, worktree_root: str) -> ToolResult:
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return ToolResult(False, "Erişim reddedildi.", 1)
    if not target.is_file():
        return ToolResult(False, f"Dosya bulunamadı: {path}", 1)
    try:
        content = target.read_text(encoding="utf-8")
        return ToolResult(True, content)
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def write_file(path: str, content: str, worktree_root: str) -> ToolResult:
    """Atomik yazım: önce .tmp'ye yaz, sonra rename."""
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return ToolResult(False, "Erişim reddedildi.", 1)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
        return ToolResult(True, f"Yazıldı: {path}")
    except Exception as e:  # noqa: BLE001
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return ToolResult(False, str(e), 1)


async def run_command(
    cmd: list[str],
    cwd: str,
    timeout: int = 120,
    worktree_root: str | None = None,
) -> ToolResult:
    """Zaman aşımı korumalı komut çalıştırma."""
    # cwd'nin worktree içinde olduğunu doğrula
    if worktree_root:
        root = Path(worktree_root).resolve()
        work_dir = Path(cwd).resolve()
        if not _is_within(work_dir, root):
            return ToolResult(False, "cwd worktree dışı.", 1)
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            proc.kill()
            return ToolResult(False, f"Zaman aşımı ({timeout}s).", 124)
        output = stdout.decode("utf-8", errors="replace")
        ok = proc.returncode == 0
        return ToolResult(ok, output, proc.returncode or 0)
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def git_worktree_add(repo_root: str, branch: str, path: str) -> ToolResult:
    return await run_command(
        ["git", "worktree", "add", "-b", branch, path],
        cwd=repo_root,
    )


async def git_commit(worktree_path: str, message: str) -> ToolResult:
    add = await run_command(["git", "add", "-A"], cwd=worktree_path)
    if not add.ok:
        return add
    return await run_command(["git", "commit", "-m", message], cwd=worktree_path)


async def git_diff(worktree_path: str) -> ToolResult:
    return await run_command(["git", "diff", "HEAD"], cwd=worktree_path)
