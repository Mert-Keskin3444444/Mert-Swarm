"""Git worktree ve GitHub PR/CI araçları.

H1-H3'ün izole git worktree'lerde paralel çalışabilmesi için gerekli altyapı:
worktree oluşturma/kaldırma, status/diff/commit/push ve `gh` CLI üzerinden
PR açma/listeleme/review/merge + CI durumu sorgulama.

Path güvenliği için kendi kontrolümüzü yazmıyoruz — `sandbox.py`'deki
resolve()+relative_to() tabanlı `_is_within` kullanılır. Komut çalıştırma da
`shell_tools.run_command`'a devredilir (worktree-kilitli, zaman aşımlı);
`cwd` zaten işlemin güvenebileceği kök olduğundan `worktree_root=cwd` ile
çağrılır.
"""
from pathlib import Path

from backend.tools.sandbox import ToolResult, _is_within
from backend.tools.shell_tools import run_command as _locked_run_command

_ALLOWED_REVIEW_EVENTS = {"approve", "request-changes", "comment"}
_ALLOWED_MERGE_METHODS = {"squash", "merge", "rebase"}


async def _run(cmd: list[str], cwd: str, timeout: int = 120) -> ToolResult:
    return await _locked_run_command(cmd, cwd=cwd, worktree_root=cwd, timeout=timeout)


async def _ensure_git_repo(path: str) -> ToolResult | None:
    if not Path(path).is_dir():
        return ToolResult(False, f"{path} bir dizin değil.", 1)
    result = await _run(["git", "rev-parse", "--is-inside-work-tree"], cwd=path)
    if not result.ok:
        return ToolResult(False, f"{path} geçerli bir git çalışma dizini değil.", 1)
    return None


async def git_clone(repo_url: str, dest: str, depth: int | None = 1) -> ToolResult:
    """Depoyu `dest`'e klonlar. `dest` var ve dolu ise reddeder."""
    dest_path = Path(dest)
    if dest_path.exists() and any(dest_path.iterdir()):
        return ToolResult(False, f"Hedef dizin boş değil: {dest}", 1)
    parent = dest_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    cmd = ["git", "clone"]
    if depth:
        cmd += ["--depth", str(depth)]
    cmd += [repo_url, str(dest_path)]
    return await _run(cmd, cwd=str(parent), timeout=600)


async def git_worktree_create(
    repo_root: str, branch: str, path: str, base: str = "origin/main"
) -> ToolResult:
    """Ana depoda yeni bir worktree + dal oluşturur (H1-H3'ün izole çalışma alanı)."""
    check = await _ensure_git_repo(repo_root)
    if check:
        return check
    root = Path(repo_root).resolve()
    wt_path = Path(path).resolve()
    if _is_within(wt_path, root):
        return ToolResult(False, "Worktree, ana depo içinde oluşturulamaz.", 1)
    if wt_path.exists() and any(wt_path.iterdir()):
        return ToolResult(False, f"Hedef dizin boş değil: {path}", 1)

    if "/" in base:
        remote = base.split("/", 1)[0]
        has_remote = await _run(["git", "remote", "get-url", remote], cwd=repo_root)
        if has_remote.ok:
            fetch = await _run(["git", "fetch", "--depth", "50", remote], cwd=repo_root, timeout=300)
            if not fetch.ok:
                return fetch
    return await _run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), base], cwd=repo_root, timeout=120
    )


async def git_worktree_remove(repo_root: str, path: str, force: bool = False) -> ToolResult:
    check = await _ensure_git_repo(repo_root)
    if check:
        return check
    cmd = ["git", "worktree", "remove", path]
    if force:
        cmd.append("--force")
    return await _run(cmd, cwd=repo_root)


async def git_status(worktree_path: str) -> ToolResult:
    check = await _ensure_git_repo(worktree_path)
    if check:
        return check
    return await _run(["git", "status", "--short", "--branch"], cwd=worktree_path)


async def git_diff(worktree_path: str, staged: bool = False) -> ToolResult:
    check = await _ensure_git_repo(worktree_path)
    if check:
        return check
    cmd = ["git", "diff"]
    if staged:
        cmd.append("--staged")
    return await _run(cmd, cwd=worktree_path)


async def git_commit(worktree_path: str, message: str) -> ToolResult:
    check = await _ensure_git_repo(worktree_path)
    if check:
        return check
    if not message.strip():
        return ToolResult(False, "Commit mesajı boş olamaz.", 1)
    add = await _run(["git", "add", "-A"], cwd=worktree_path)
    if not add.ok:
        return add
    nothing_staged = await _run(["git", "diff", "--staged", "--quiet"], cwd=worktree_path)
    if nothing_staged.ok:
        return ToolResult(False, "Commit edilecek değişiklik yok.", 1)
    return await _run(["git", "commit", "-m", message], cwd=worktree_path)


async def git_push(
    worktree_path: str, branch: str | None = None, remote: str = "origin", set_upstream: bool = True
) -> ToolResult:
    check = await _ensure_git_repo(worktree_path)
    if check:
        return check
    if branch is None:
        current = await _run(["git", "branch", "--show-current"], cwd=worktree_path)
        if not current.ok or not current.output.strip():
            return ToolResult(False, "Aktif dal bulunamadı.", 1)
        branch = current.output.strip()
    # push.negotiate=true: shallow worktree'den push ederken sunucuya zaten
    # sahip olduğu commit'leri tekrar yüklemeyi önler (ince paket pazarlığı).
    cmd = ["git", "-c", "push.negotiate=true", "push"]
    cmd += ["-u", remote, branch] if set_upstream else [remote, branch]
    return await _run(cmd, cwd=worktree_path, timeout=300)


async def github_pr_create(
    worktree_path: str,
    title: str,
    body: str,
    base: str = "main",
    draft: bool = False,
    head: str | None = None,
) -> ToolResult:
    """`gh pr create` ile PR açar. Proje kuralı gereği varsayılan olarak draft AÇILMAZ
    (draft=False) — isteyen çağıran taraf açıkça `draft=True` geçmeli."""
    check = await _ensure_git_repo(worktree_path)
    if check:
        return check
    cmd = ["gh", "pr", "create", "--title", title, "--body", body, "--base", base]
    if draft:
        cmd.append("--draft")
    if head:
        cmd += ["--head", head]
    return await _run(cmd, cwd=worktree_path, timeout=60)


async def github_pr_list(repo_root: str, state: str = "open", limit: int = 30) -> ToolResult:
    cmd = [
        "gh", "pr", "list",
        "--state", state,
        "--limit", str(limit),
        "--json", "number,title,headRefName,isDraft,url,statusCheckRollup",
    ]
    return await _run(cmd, cwd=repo_root, timeout=30)


async def github_pr_review(
    repo_root: str, pr_number: int, event: str, body: str = ""
) -> ToolResult:
    if event not in _ALLOWED_REVIEW_EVENTS:
        return ToolResult(False, f"Geçersiz event: {event} (izinli: {sorted(_ALLOWED_REVIEW_EVENTS)})", 1)
    cmd = ["gh", "pr", "review", str(pr_number), f"--{event}"]
    if body:
        cmd += ["--body", body]
    return await _run(cmd, cwd=repo_root, timeout=30)


async def github_pr_merge(repo_root: str, pr_number: int, method: str = "squash") -> ToolResult:
    """PR'ı birleştirir. Çağıran taraf (engine/roles.py) `can_merge_pr` yetkisini
    kendi katmanında denetlemelidir — bu araç yalnızca `gh pr merge`'i sarar."""
    if method not in _ALLOWED_MERGE_METHODS:
        return ToolResult(False, f"Geçersiz method: {method} (izinli: {sorted(_ALLOWED_MERGE_METHODS)})", 1)
    cmd = ["gh", "pr", "merge", str(pr_number), f"--{method}"]
    return await _run(cmd, cwd=repo_root, timeout=60)


async def github_ci_status(
    repo_root: str, pr_number: int | None = None, ref: str | None = None
) -> ToolResult:
    """`pr_number` verilirse o PR'ın check'lerini, `ref` verilirse son workflow run'larını döner."""
    if pr_number is not None:
        cmd = ["gh", "pr", "checks", str(pr_number), "--json", "name,state,bucket"]
    elif ref:
        cmd = [
            "gh", "run", "list",
            "--branch", ref,
            "--limit", "5",
            "--json", "status,conclusion,name,headBranch,url",
        ]
    else:
        return ToolResult(False, "pr_number veya ref belirtilmeli.", 1)
    return await _run(cmd, cwd=repo_root, timeout=30)
