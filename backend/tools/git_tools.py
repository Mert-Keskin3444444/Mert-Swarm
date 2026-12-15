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


def _require_own_worktree(path: str, worktree_root: str | None) -> ToolResult | None:
    """`path`'in çağıranın KENDİ worktree_root'uyla tam eşleştiğini doğrular.

    Containment (alt dizin) değil, tam eşleşme aranır: bir worktree, ajanın
    tüm sandbox'ıdır — "kendi worktree'nin altında başka bir worktree"
    kavramı yoktur. worktree_root, dispatch_tool_call tarafından sunucu
    tarafında enjekte edilir; model bu değeri hiç görmez/seçemez, bu yüzden
    halüsinasyon veya prompt injection ile başka bir ajanın worktree'sini
    hedefleyemez.
    """
    if worktree_root is None or Path(path).resolve() != Path(worktree_root).resolve():
        return ToolResult(False, "Sadece kendi worktree'ni oluşturabilir/kaldırabilirsin.", 403)
    return None


async def git_worktree_create(
    repo_root: str,
    branch: str,
    path: str,
    base: str = "origin/main",
    worktree_root: str | None = None,
) -> ToolResult:
    """Ana depoda yeni bir worktree + dal oluşturur (H1-H3'ün izole çalışma alanı)."""
    denied = _require_own_worktree(path, worktree_root)
    if denied:
        return denied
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


async def git_worktree_remove(
    repo_root: str, path: str, force: bool = False, worktree_root: str | None = None
) -> ToolResult:
    denied = _require_own_worktree(path, worktree_root)
    if denied:
        return denied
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


# --- Registry adaptörleri ----------------------------------------------------
# dispatch_tool_call, requires_worktree=True olan araçlara sunucu tarafında
# "worktree_root" adlı bir kwarg enjekte eder (model bu parametreyi asla
# göremez/seçemez). git_status/diff/commit/push ve github_pr_create agent'ın
# KENDİ worktree'sinde çalıştığından bu şekilde kaydedilir. git_worktree_create/
# remove da requires_worktree=True'dur — "path" model parametresi olarak kalır,
# ama handler enjekte edilen worktree_root ile `path`'in TAM eşleştiğini
# doğrular (_require_own_worktree), yani bir ajan başka bir ajanın worktree'sini
# oluşturamaz/silemez. git_clone (worktree kavramı henüz yok, ana repo klonlama)
# ve repo genelini etkileyen github_pr_list/review/merge/ci_status ise
# requires_worktree=False ile, repo_root'u model parametresi olarak alır.


async def _git_status_tool(worktree_root: str) -> ToolResult:
    return await git_status(worktree_root)


async def _git_diff_tool(worktree_root: str, staged: bool = False) -> ToolResult:
    return await git_diff(worktree_root, staged=staged)


async def _git_commit_tool(worktree_root: str, message: str) -> ToolResult:
    return await git_commit(worktree_root, message)


async def _git_push_tool(
    worktree_root: str, branch: str | None = None, remote: str = "origin", set_upstream: bool = True
) -> ToolResult:
    return await git_push(worktree_root, branch=branch, remote=remote, set_upstream=set_upstream)


async def _github_pr_create_tool(
    worktree_root: str, title: str, body: str, base: str = "main", head: str | None = None
) -> ToolResult:
    # draft her zaman False: proje kuralı artık hiçbir ajanın draft PR açmamasını zorunlu kılıyor.
    return await github_pr_create(worktree_root, title, body, base=base, draft=False, head=head)


def register_tools() -> None:
    """git_tools fonksiyonlarını merkezi registry'ye kaydeder.

    Mutasyon yapan araçlar (worktree oluşturma/kaldırma, commit, push, PR
    açma/merge etme) sadece kodcu rollerine (H1-H4) açılır — PR merge ayrıca
    `defn.can_merge_pr` ile (sadece PR Merge rolü) daha da daraltılır. Salt-okunur
    araçlar (git_status/diff, github_pr_list, github_ci_status) git_tools
    modülüne erişimi olan her role açıktır.
    """
    from backend.agents.roles import AGENTS, AgentRole
    from backend.tools.registry import ToolSpec, register

    module_roles = frozenset(
        role for role, defn in AGENTS.items() if "git_tools" in defn.allowed_tool_roles
    )
    write_roles = frozenset({AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4}) & module_roles
    merge_roles = frozenset(role for role, defn in AGENTS.items() if defn.can_merge_pr) & module_roles
    review_roles = (write_roles | {AgentRole.KK}) & module_roles

    register(ToolSpec(
        name="git_clone",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_clone",
                "description": "Bir GitHub deposunu belirtilen dizine klonlar.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_url": {"type": "string"},
                        "dest": {"type": "string"},
                        "depth": {"type": "integer", "default": 1},
                    },
                    "required": ["repo_url", "dest"],
                },
            },
        },
        handler=git_clone,
        allowed_roles=write_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="git_worktree_create",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_worktree_create",
                "description": "Ana depoda yeni bir izole worktree + dal oluşturur (H1-H4'ün kendi çalışma alanı).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_root": {"type": "string"},
                        "branch": {"type": "string"},
                        "path": {"type": "string"},
                        "base": {"type": "string", "default": "origin/main"},
                    },
                    "required": ["repo_root", "branch", "path"],
                },
            },
        },
        handler=git_worktree_create,
        allowed_roles=write_roles,
        requires_worktree=True,
    ))
    register(ToolSpec(
        name="git_worktree_remove",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_worktree_remove",
                "description": "Bir worktree'yi kaldırır.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_root": {"type": "string"},
                        "path": {"type": "string"},
                        "force": {"type": "boolean", "default": False},
                    },
                    "required": ["repo_root", "path"],
                },
            },
        },
        handler=git_worktree_remove,
        allowed_roles=write_roles,
        requires_worktree=True,
    ))
    register(ToolSpec(
        name="git_status",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_status",
                "description": "Kendi worktree'nin kısa git status çıktısını döner.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        handler=_git_status_tool,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="git_diff",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_diff",
                "description": "Kendi worktree'nin diff'ini döner.",
                "parameters": {
                    "type": "object",
                    "properties": {"staged": {"type": "boolean", "default": False}},
                },
            },
        },
        handler=_git_diff_tool,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="git_commit",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_commit",
                "description": "Kendi worktree'nde tüm değişiklikleri commit eder.",
                "parameters": {
                    "type": "object",
                    "properties": {"message": {"type": "string"}},
                    "required": ["message"],
                },
            },
        },
        handler=_git_commit_tool,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="git_push",
        openai_schema={
            "type": "function",
            "function": {
                "name": "git_push",
                "description": "Kendi worktree'nin dalını uzak depoya gönderir.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "branch": {"type": "string"},
                        "remote": {"type": "string", "default": "origin"},
                        "set_upstream": {"type": "boolean", "default": True},
                    },
                },
            },
        },
        handler=_git_push_tool,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="github_pr_create",
        openai_schema={
            "type": "function",
            "function": {
                "name": "github_pr_create",
                "description": "Kendi worktree'nin dalından GitHub'da PR açar (proje kuralı: her zaman draft=false).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "body": {"type": "string"},
                        "base": {"type": "string", "default": "main"},
                        "head": {"type": "string"},
                    },
                    "required": ["title", "body"],
                },
            },
        },
        handler=_github_pr_create_tool,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="github_pr_list",
        openai_schema={
            "type": "function",
            "function": {
                "name": "github_pr_list",
                "description": "Açık/kapalı PR'ları listeler.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_root": {"type": "string"},
                        "state": {"type": "string", "default": "open"},
                        "limit": {"type": "integer", "default": 30},
                    },
                    "required": ["repo_root"],
                },
            },
        },
        handler=github_pr_list,
        allowed_roles=module_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="github_pr_review",
        openai_schema={
            "type": "function",
            "function": {
                "name": "github_pr_review",
                "description": "Bir PR'a review bırakır (approve/request-changes/comment).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_root": {"type": "string"},
                        "pr_number": {"type": "integer"},
                        "event": {"type": "string", "enum": sorted(_ALLOWED_REVIEW_EVENTS)},
                        "body": {"type": "string", "default": ""},
                    },
                    "required": ["repo_root", "pr_number", "event"],
                },
            },
        },
        handler=github_pr_review,
        allowed_roles=review_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="github_pr_merge",
        openai_schema={
            "type": "function",
            "function": {
                "name": "github_pr_merge",
                "description": "Bir PR'ı birleştirir (sadece PR Merge rolü).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_root": {"type": "string"},
                        "pr_number": {"type": "integer"},
                        "method": {"type": "string", "enum": sorted(_ALLOWED_MERGE_METHODS)},
                    },
                    "required": ["repo_root", "pr_number"],
                },
            },
        },
        handler=github_pr_merge,
        allowed_roles=merge_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="github_ci_status",
        openai_schema={
            "type": "function",
            "function": {
                "name": "github_ci_status",
                "description": "Bir PR'ın check'lerini veya bir dalın son workflow run'larını döner.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_root": {"type": "string"},
                        "pr_number": {"type": "integer"},
                        "ref": {"type": "string"},
                    },
                    "required": ["repo_root"],
                },
            },
        },
        handler=github_ci_status,
        allowed_roles=module_roles,
        requires_worktree=False,
    ))
