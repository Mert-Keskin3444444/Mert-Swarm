"""fs_tools.py unit testleri — sandbox/path-traversal odaklı."""
from pathlib import Path

import pytest

from backend.tools import fs_tools
from backend.tools.fs_tools import (
    create_project_dir,
    delete_file,
    edit_file,
    glob_search,
    grep_search,
    list_files,
    move_or_copy,
    read_file,
    write_file,
)


@pytest.fixture
def tmp_worktree(tmp_path: Path) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("def foo():\n    return 1\n")
    (tmp_path / "src" / "util.py").write_text("class Helper:\n    pass\n")
    (tmp_path / "README.md").write_text("line1\nline2\nline3\n")
    return str(tmp_path)


# --- create_project_dir ---


@pytest.mark.asyncio
async def test_create_project_dir_ok(tmp_worktree):
    result = await create_project_dir("new/nested", tmp_worktree)
    assert result.ok
    assert Path(tmp_worktree, "new", "nested").is_dir()


@pytest.mark.asyncio
async def test_create_project_dir_path_traversal(tmp_worktree):
    result = await create_project_dir("../evil", tmp_worktree)
    assert not result.ok
    assert "reddedildi" in result.output


# --- list_files ---


@pytest.mark.asyncio
async def test_list_files_recursive(tmp_worktree):
    result = await list_files(".", tmp_worktree, recursive=True)
    assert result.ok
    assert "src/main.py" in result.output or "src\\main.py" in result.output


@pytest.mark.asyncio
async def test_list_files_sibling_dir_prefix_bypass(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    result = await list_files(f"../{sibling.name}", str(root))
    assert not result.ok


# --- glob_search ---


@pytest.mark.asyncio
async def test_glob_search_finds_py_files(tmp_worktree):
    result = await glob_search("**/*.py", tmp_worktree)
    assert result.ok
    assert "src/main.py" in result.output
    assert "src/util.py" in result.output


@pytest.mark.asyncio
async def test_glob_search_no_escape(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("gizli")
    result = await glob_search("../work-evil/*.txt", str(root))
    assert result.ok
    assert "secret" not in result.output


# --- grep_search ---


@pytest.mark.asyncio
async def test_grep_search_matches(tmp_worktree):
    result = await grep_search("def foo", tmp_worktree)
    assert result.ok
    assert "src/main.py:1:def foo():" in result.output


@pytest.mark.asyncio
async def test_grep_search_invalid_regex(tmp_worktree):
    result = await grep_search("(unclosed", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_grep_search_path_traversal(tmp_worktree):
    result = await grep_search("x", tmp_worktree, path="../../etc")
    assert not result.ok


# --- read_file (satır aralığı) ---


@pytest.mark.asyncio
async def test_read_file_full(tmp_worktree):
    result = await read_file("README.md", tmp_worktree)
    assert result.ok
    assert result.output == "line1\nline2\nline3\n"


@pytest.mark.asyncio
async def test_read_file_line_range(tmp_worktree):
    result = await read_file("README.md", tmp_worktree, start_line=2, end_line=2)
    assert result.ok
    assert result.output == "line2\n"


@pytest.mark.asyncio
async def test_read_file_invalid_range(tmp_worktree):
    result = await read_file("README.md", tmp_worktree, start_line=10, end_line=20)
    assert not result.ok


@pytest.mark.asyncio
async def test_read_file_path_traversal(tmp_worktree):
    result = await read_file("../../etc/passwd", tmp_worktree)
    assert not result.ok


# --- write_file (atomik) ---


@pytest.mark.asyncio
async def test_write_file_atomic(tmp_worktree):
    result = await write_file("out.txt", "merhaba", tmp_worktree)
    assert result.ok
    assert Path(tmp_worktree, "out.txt").read_text() == "merhaba"
    assert not Path(tmp_worktree, "out.txt.tmp").exists()


@pytest.mark.asyncio
async def test_write_file_path_traversal(tmp_worktree):
    result = await write_file("../evil.txt", "hack", tmp_worktree)
    assert not result.ok


# --- edit_file (hedefli yama) ---


@pytest.mark.asyncio
async def test_edit_file_single_match(tmp_worktree):
    result = await edit_file("src/main.py", "return 1", "return 2", tmp_worktree)
    assert result.ok
    assert "return 2" in Path(tmp_worktree, "src", "main.py").read_text()


@pytest.mark.asyncio
async def test_edit_file_no_match(tmp_worktree):
    result = await edit_file("src/main.py", "nonexistent", "x", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_edit_file_multiple_matches_without_replace_all(tmp_worktree):
    Path(tmp_worktree, "dup.txt").write_text("a\na\n")
    result = await edit_file("dup.txt", "a", "b", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_edit_file_multiple_matches_with_replace_all(tmp_worktree):
    Path(tmp_worktree, "dup.txt").write_text("a\na\n")
    result = await edit_file("dup.txt", "a", "b", tmp_worktree, replace_all=True)
    assert result.ok
    assert Path(tmp_worktree, "dup.txt").read_text() == "b\nb\n"


@pytest.mark.asyncio
async def test_edit_file_path_traversal(tmp_worktree):
    result = await edit_file("../../etc/passwd", "root", "hacked", tmp_worktree)
    assert not result.ok


# --- move_or_copy ---


@pytest.mark.asyncio
async def test_move_file(tmp_worktree):
    result = await move_or_copy("README.md", "moved/README.md", tmp_worktree, mode="move")
    assert result.ok
    assert not Path(tmp_worktree, "README.md").exists()
    assert Path(tmp_worktree, "moved", "README.md").exists()


@pytest.mark.asyncio
async def test_copy_file(tmp_worktree):
    result = await move_or_copy("README.md", "copy/README.md", tmp_worktree, mode="copy")
    assert result.ok
    assert Path(tmp_worktree, "README.md").exists()
    assert Path(tmp_worktree, "copy", "README.md").exists()


@pytest.mark.asyncio
async def test_move_or_copy_src_path_traversal(tmp_worktree):
    result = await move_or_copy("../../etc/passwd", "stolen.txt", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_move_or_copy_dst_path_traversal(tmp_worktree):
    result = await move_or_copy("README.md", "../../evil.txt", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_move_or_copy_invalid_mode(tmp_worktree):
    result = await move_or_copy("README.md", "dst.txt", tmp_worktree, mode="teleport")
    assert not result.ok


# --- delete_file ---


@pytest.mark.asyncio
async def test_delete_file_ok(tmp_worktree):
    result = await delete_file("README.md", tmp_worktree)
    assert result.ok
    assert not Path(tmp_worktree, "README.md").exists()


@pytest.mark.asyncio
async def test_delete_dir_recursive(tmp_worktree):
    result = await delete_file("src", tmp_worktree)
    assert result.ok
    assert not Path(tmp_worktree, "src").exists()


@pytest.mark.asyncio
async def test_delete_root_refused(tmp_worktree):
    result = await delete_file(".", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_delete_file_path_traversal(tmp_worktree):
    result = await delete_file("../../etc/passwd", tmp_worktree)
    assert not result.ok


class TestRegisterTools:
    """register_tools() -> merkezi registry entegrasyonu."""

    @pytest.fixture(autouse=True)
    def _clean_registry(self):
        from backend.tools import registry
        registry.unregister_all()
        yield
        registry.unregister_all()

    def test_registers_all_eight_functions(self):
        from backend.tools import fs_tools, registry

        fs_tools.register_tools()
        for name in (
            "create_project_dir", "list_files", "glob_search", "grep_search",
            "read_file", "write_file", "edit_file", "move_or_copy", "delete_file",
        ):
            assert name in registry.TOOL_REGISTRY

    def test_mutating_ops_restricted_to_coder_roles(self):
        from backend.agents.roles import AgentRole
        from backend.tools import fs_tools, registry

        fs_tools.register_tools()
        for name in ("write_file", "edit_file", "move_or_copy", "delete_file", "create_project_dir"):
            allowed = registry.TOOL_REGISTRY[name].allowed_roles
            assert allowed == {AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4}

    def test_read_only_ops_available_to_every_role_with_fs_access(self):
        from backend.agents.roles import AGENTS, AgentRole
        from backend.tools import fs_tools, registry

        fs_tools.register_tools()
        expected = frozenset(
            role for role, defn in AGENTS.items() if "fs_tools" in defn.allowed_tool_roles
        )
        assert registry.TOOL_REGISTRY["read_file"].allowed_roles == expected
        assert AgentRole.KK in expected  # KK denetim amaçlı okuyabilmeli

    @pytest.mark.asyncio
    async def test_dispatch_tool_call_denies_kk_write_file(self):
        from backend.agents.roles import AgentRole
        from backend.tools import fs_tools, registry

        fs_tools.register_tools()
        result = await registry.dispatch_tool_call(
            AgentRole.KK, "write_file", {"path": "x.txt", "content": "y"}, worktree_root="/tmp"
        )
        assert not result.ok
        assert result.exit_code == 403


class TestWorktreeRootNone:
    """worktree_root=None senaryosu (worktree'si olmayan GM/Y1/Y2/KK/Araştırmacı rolleri).

    Bug: bu roller salt-okunur fonksiyonları çağırdığında Path(None) TypeError
    fırlatıyor, registry bunu yakalayıp yanıltıcı bir "Geçersiz argümanlar"
    400 hatasına çeviriyordu. Kök neden düzeltmesi: salt-okunur fonksiyonlar
    None geldiğinde ortak _DEFAULT_READONLY_ROOT'a düşer; mutasyon
    fonksiyonları ise net bir ToolResult hatası döner (çökme yok, TypeError
    sızıntısı yok).
    """

    @pytest.fixture(autouse=True)
    def _default_readonly_root(self, tmp_worktree, monkeypatch):
        """_DEFAULT_READONLY_ROOT'u testin kendi worktree'sine yönlendirir."""
        monkeypatch.setattr(fs_tools, "_DEFAULT_READONLY_ROOT", tmp_worktree)
        return tmp_worktree

    # --- salt-okunur fonksiyonlar: None -> ortak denetim köküne düşer ---

    @pytest.mark.asyncio
    async def test_list_files_none_falls_back_to_default_root(self):
        result = await list_files(".", None)
        assert result.ok
        assert "src" in result.output

    @pytest.mark.asyncio
    async def test_glob_search_none_falls_back_to_default_root(self):
        result = await glob_search("**/*.py", None)
        assert result.ok
        assert "src/main.py" in result.output

    @pytest.mark.asyncio
    async def test_grep_search_none_falls_back_to_default_root(self):
        result = await grep_search("def foo", None)
        assert result.ok
        assert "src/main.py:1:def foo():" in result.output

    @pytest.mark.asyncio
    async def test_read_file_none_falls_back_to_default_root(self):
        result = await read_file("README.md", None)
        assert result.ok
        assert result.output == "line1\nline2\nline3\n"

    # --- mutasyon fonksiyonları: None -> net hata, çökme/yanlış mesaj yok ---

    @pytest.mark.asyncio
    async def test_create_project_dir_none_returns_clear_error(self):
        result = await create_project_dir("x", None)
        assert not result.ok
        assert "worktree" in result.output.lower()
        assert "Geçersiz argümanlar" not in result.output

    @pytest.mark.asyncio
    async def test_write_file_none_returns_clear_error(self):
        result = await write_file("x.txt", "y", None)
        assert not result.ok
        assert "worktree" in result.output.lower()
        assert "Geçersiz argümanlar" not in result.output

    @pytest.mark.asyncio
    async def test_edit_file_none_returns_clear_error(self):
        result = await edit_file("x.txt", "a", "b", None)
        assert not result.ok
        assert "worktree" in result.output.lower()

    @pytest.mark.asyncio
    async def test_move_or_copy_none_returns_clear_error(self):
        result = await move_or_copy("a.txt", "b.txt", None)
        assert not result.ok
        assert "worktree" in result.output.lower()

    @pytest.mark.asyncio
    async def test_delete_file_none_returns_clear_error(self):
        result = await delete_file("x.txt", None)
        assert not result.ok
        assert "worktree" in result.output.lower()

    @pytest.mark.asyncio
    async def test_dispatch_tool_call_list_files_without_worktree_no_longer_misleading(self):
        """Uçtan uca: registry üzerinden worktree_root=None ile çağrı artık 400
        "Geçersiz argümanlar" değil, gerçek bir sonuç (ok=True) döner."""
        from backend.agents.roles import AgentRole
        from backend.tools import registry

        registry.unregister_all()
        fs_tools.register_tools()
        try:
            result = await registry.dispatch_tool_call(
                AgentRole.KK, "list_files", {"path": "."}, worktree_root=None
            )
            assert result.ok
            assert "src" in result.output
        finally:
            registry.unregister_all()

    @pytest.mark.asyncio
    async def test_dispatch_tool_call_write_file_without_worktree_clear_error(self):
        """Mutasyon aracı worktree'siz çağrılırsa (normalde role kontrolü zaten
        engeller) yine de çökme/TypeError sızıntısı yerine net bir hata döner."""
        from backend.agents.roles import AgentRole
        from backend.tools import registry

        registry.unregister_all()
        fs_tools.register_tools()
        try:
            result = await registry.dispatch_tool_call(
                AgentRole.H1, "write_file", {"path": "x.txt", "content": "y"}, worktree_root=None
            )
            assert not result.ok
            assert "Geçersiz argümanlar" not in result.output
        finally:
            registry.unregister_all()
