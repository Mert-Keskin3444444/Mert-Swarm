"""git_tools unit testleri: worktree/commit/push gerçek yerel depolarla,
github_* araçları ise `gh` çağrılmadan argv doğrulamasıyla test edilir.
"""
from pathlib import Path

import pytest
import pytest_asyncio

from backend.tools import git_tools
from backend.tools.git_tools import (
    git_clone,
    git_commit,
    git_diff,
    git_push,
    git_status,
    git_worktree_create,
    git_worktree_remove,
    github_ci_status,
    github_pr_create,
    github_pr_merge,
    github_pr_review,
    register_tools,
)
from backend.tools.sandbox import ToolResult, run_command


async def _init_repo(path: Path) -> None:
    await run_command(["git", "init", "-q", "-b", "main"], cwd=str(path))
    await run_command(["git", "config", "user.email", "test@example.com"], cwd=str(path))
    await run_command(["git", "config", "user.name", "Test"], cwd=str(path))
    (path / "README.md").write_text("# init\n")
    await run_command(["git", "add", "-A"], cwd=str(path))
    await run_command(["git", "commit", "-q", "-m", "init"], cwd=str(path))


@pytest_asyncio.fixture
async def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    await _init_repo(root)
    return root


@pytest.fixture
def clean_registry():
    from backend.tools import registry

    registry.unregister_all()
    yield registry
    registry.unregister_all()


@pytest.mark.asyncio
async def test_git_status_on_clean_repo(repo):
    result = await git_status(str(repo))
    assert result.ok
    assert "main" in result.output


@pytest.mark.asyncio
async def test_git_status_rejects_non_git_dir(tmp_path):
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    result = await git_status(str(not_a_repo))
    assert not result.ok


@pytest.mark.asyncio
async def test_git_commit_and_diff(repo):
    (repo / "a.txt").write_text("hello")
    diff_before = await git_diff(str(repo))
    assert diff_before.ok
    assert diff_before.output == ""  # untracked dosya 'git diff'te görünmez

    commit = await git_commit(str(repo), "add a.txt")
    assert commit.ok

    nothing = await git_commit(str(repo), "empty commit attempt")
    assert not nothing.ok
    assert "değişiklik yok" in nothing.output


@pytest.mark.asyncio
async def test_git_commit_rejects_empty_message(repo):
    (repo / "b.txt").write_text("x")
    result = await git_commit(str(repo), "   ")
    assert not result.ok


@pytest.mark.asyncio
async def test_git_worktree_create_and_remove(repo, tmp_path):
    wt_path = tmp_path / "wt-h1"
    created = await git_worktree_create(
        str(repo), "h1-branch", str(wt_path), base="main", worktree_root=str(wt_path)
    )
    assert created.ok, created.output
    assert (wt_path / "README.md").exists()

    removed = await git_worktree_remove(
        str(repo), str(wt_path), force=True, worktree_root=str(wt_path)
    )
    assert removed.ok


@pytest.mark.asyncio
async def test_git_worktree_create_rejects_path_inside_repo(repo):
    inside = repo / "nested-wt"
    result = await git_worktree_create(
        str(repo), "bad-branch", str(inside), base="main", worktree_root=str(inside)
    )
    assert not result.ok
    assert "içinde oluşturulamaz" in result.output


@pytest.mark.asyncio
async def test_git_worktree_create_rejects_foreign_worktree_root(repo, tmp_path):
    """Bir ajan, enjekte edilen worktree_root dışında bir path hedefleyemez
    (ör. başka bir ajanın worktree'sini oluşturmaya çalışmak)."""
    own_wt = tmp_path / "wt-h1"
    other_wt = tmp_path / "wt-h2"
    result = await git_worktree_create(
        str(repo), "h1-branch", str(other_wt), base="main", worktree_root=str(own_wt)
    )
    assert not result.ok
    assert result.exit_code == 403
    assert not other_wt.exists()


@pytest.mark.asyncio
async def test_git_worktree_create_rejects_missing_worktree_root(repo, tmp_path):
    wt_path = tmp_path / "wt-h1"
    result = await git_worktree_create(str(repo), "h1-branch", str(wt_path), base="main")
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_git_worktree_remove_rejects_foreign_worktree_root(repo, tmp_path):
    """Bir ajan, enjekte edilen worktree_root dışında bir path'i silmeye çalışamaz
    (ör. başka bir ajanın worktree'sini silmek)."""
    own_wt = tmp_path / "wt-h1"
    other_wt = tmp_path / "wt-h2"
    created = await git_worktree_create(
        str(repo), "h2-branch", str(other_wt), base="main", worktree_root=str(other_wt)
    )
    assert created.ok, created.output

    result = await git_worktree_remove(
        str(repo), str(other_wt), force=True, worktree_root=str(own_wt)
    )
    assert not result.ok
    assert result.exit_code == 403
    assert other_wt.exists()  # silinmedi


@pytest.mark.asyncio
async def test_git_push_to_local_bare_remote(repo, tmp_path):
    bare = tmp_path / "bare.git"
    init_bare = await run_command(["git", "init", "-q", "--bare", str(bare)], cwd=str(tmp_path))
    assert init_bare.ok
    add_remote = await run_command(["git", "remote", "add", "origin", str(bare)], cwd=str(repo))
    assert add_remote.ok

    push = await git_push(str(repo))
    assert push.ok, push.output


@pytest.mark.asyncio
async def test_git_clone_rejects_nonempty_dest(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "existing.txt").write_text("x")
    result = await git_clone("https://example.invalid/repo.git", str(dest))
    assert not result.ok
    assert "boş değil" in result.output


@pytest.mark.asyncio
async def test_github_pr_create_builds_draft_flag(repo, monkeypatch):
    captured = {}

    async def fake_run(cmd, cwd, timeout=120):
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        return ToolResult(True, "https://github.com/owner/repo/pull/1")

    monkeypatch.setattr(git_tools, "_run", fake_run)

    result = await github_pr_create(str(repo), "başlık", "gövde", base="main", draft=True)
    assert result.ok
    assert "--draft" in captured["cmd"]
    assert "--base" in captured["cmd"]
    assert captured["cwd"] == str(repo)


@pytest.mark.asyncio
async def test_github_pr_create_default_is_not_draft(repo, monkeypatch):
    """Proje kuralı: draft PR yasak, varsayılan draft=False olmalı."""
    captured = {}

    async def fake_run(cmd, cwd, timeout=120):
        captured["cmd"] = cmd
        return ToolResult(True, "https://github.com/owner/repo/pull/2")

    monkeypatch.setattr(git_tools, "_run", fake_run)

    result = await github_pr_create(str(repo), "başlık", "gövde")
    assert result.ok
    assert "--draft" not in captured["cmd"]


@pytest.mark.asyncio
async def test_github_pr_review_rejects_invalid_event(repo):
    result = await github_pr_review(str(repo), 1, "delete-everything")
    assert not result.ok
    assert "Geçersiz event" in result.output


@pytest.mark.asyncio
async def test_github_pr_merge_rejects_invalid_method(repo):
    result = await github_pr_merge(str(repo), 1, "force-push")
    assert not result.ok
    assert "Geçersiz method" in result.output


@pytest.mark.asyncio
async def test_github_ci_status_requires_pr_or_ref(repo):
    result = await github_ci_status(str(repo))
    assert not result.ok


@pytest.mark.asyncio
async def test_github_ci_status_builds_run_list_for_ref(repo, monkeypatch):
    captured = {}

    async def fake_run(cmd, cwd, timeout=120):
        captured["cmd"] = cmd
        return ToolResult(True, "[]")

    monkeypatch.setattr(git_tools, "_run", fake_run)

    result = await github_ci_status(str(repo), ref="h4-branch")
    assert result.ok
    assert "run" in captured["cmd"]
    assert "--branch" in captured["cmd"]


def test_register_tools_populates_registry(clean_registry):
    register_tools()
    assert set(clean_registry.TOOL_REGISTRY) == {
        "git_clone", "git_worktree_create", "git_worktree_remove",
        "git_status", "git_diff", "git_commit", "git_push",
        "github_pr_create", "github_pr_list", "github_pr_review",
        "github_pr_merge", "github_ci_status",
    }


def test_register_tools_merge_restricted_to_pr_merge_role(clean_registry):
    from backend.agents.roles import AgentRole

    register_tools()
    merge_spec = clean_registry.TOOL_REGISTRY["github_pr_merge"]
    assert merge_spec.allowed_roles == {AgentRole.PR_MERGE}
    assert AgentRole.H4 not in merge_spec.allowed_roles


def test_register_tools_write_ops_restricted_to_coder_roles(clean_registry):
    from backend.agents.roles import AgentRole

    register_tools()
    commit_spec = clean_registry.TOOL_REGISTRY["git_commit"]
    assert AgentRole.H4 in commit_spec.allowed_roles
    assert AgentRole.KK not in commit_spec.allowed_roles
    assert AgentRole.RESEARCHER not in commit_spec.allowed_roles

    # KK PR'ları inceleyebilmeli ama commit/push yapamaz.
    review_spec = clean_registry.TOOL_REGISTRY["github_pr_review"]
    assert AgentRole.KK in review_spec.allowed_roles


@pytest.mark.asyncio
async def test_dispatch_git_status_injects_worktree_root(clean_registry, repo):
    from backend.agents.roles import AgentRole

    register_tools()
    result = await clean_registry.dispatch_tool_call(
        AgentRole.H4, "git_status", {}, worktree_root=str(repo)
    )
    assert result.ok
    assert "main" in result.output


@pytest.mark.asyncio
async def test_dispatch_github_pr_create_forces_non_draft(clean_registry, repo, monkeypatch):
    from backend.agents.roles import AgentRole

    captured = {}

    async def fake_run(cmd, cwd, timeout=120):
        captured["cmd"] = cmd
        return ToolResult(True, "https://github.com/owner/repo/pull/3")

    monkeypatch.setattr(git_tools, "_run", fake_run)

    register_tools()
    result = await clean_registry.dispatch_tool_call(
        AgentRole.H4,
        "github_pr_create",
        {"title": "t", "body": "b"},
        worktree_root=str(repo),
    )
    assert result.ok
    assert "--draft" not in captured["cmd"]


@pytest.mark.asyncio
async def test_dispatch_github_pr_merge_rejects_non_merge_role(clean_registry, repo):
    from backend.agents.roles import AgentRole

    register_tools()
    result = await clean_registry.dispatch_tool_call(
        AgentRole.H4,
        "github_pr_merge",
        {"repo_root": str(repo), "pr_number": 1},
    )
    assert not result.ok
    assert "Yetki reddedildi" in result.output
