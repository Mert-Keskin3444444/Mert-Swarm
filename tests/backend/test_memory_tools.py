"""memory_tools.py unit testleri — SQLite+FTS5 hafıza ve sembol indeksi."""
from pathlib import Path

import pytest

from backend.tools import memory_tools


@pytest.fixture(autouse=True)
def isolate_db(tmp_path, monkeypatch):
    """Her test ayrı bir sqlite dosyası kullanır (gerçek db'yi kirletmez)."""
    monkeypatch.setattr(memory_tools, "DB_PATH", tmp_path / "test_memory.db")
    yield


@pytest.mark.asyncio
async def test_save_and_search_memory():
    save = await memory_tools.save_memory("h1", "fs_tools sandbox ile tamamlandı", kind="note")
    assert save.ok
    result = await memory_tools.search_memory("sandbox")
    assert result.ok
    assert "fs_tools sandbox ile tamamlandı" in result.output


@pytest.mark.asyncio
async def test_search_memory_no_match():
    await memory_tools.save_memory("h1", "alakasız içerik", kind="note")
    result = await memory_tools.search_memory("bulunmayankelime")
    assert result.ok
    assert result.output == ""


@pytest.mark.asyncio
async def test_search_memory_special_chars_do_not_crash():
    await memory_tools.save_memory("h1", "AND OR NOT test", kind="note")
    result = await memory_tools.search_memory('AND OR NOT "quoted"')
    assert result.ok


@pytest.mark.asyncio
async def test_list_decisions_filters_kind():
    await memory_tools.save_memory("genel_mudur", "H2 registry önce merge edilecek", kind="decision")
    await memory_tools.save_memory("h1", "sıradan not", kind="note")
    result = await memory_tools.list_decisions()
    assert result.ok
    assert "H2 registry önce merge edilecek" in result.output
    assert "sıradan not" not in result.output


@pytest.fixture
def tmp_worktree(tmp_path: Path) -> str:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "main.py").write_text("def foo():\n    pass\n\n\nclass Bar:\n    pass\n")
    return str(root)


@pytest.mark.asyncio
async def test_find_symbol_function(tmp_worktree):
    result = await memory_tools.find_symbol("foo", tmp_worktree)
    assert result.ok
    assert "src/main.py:1 def foo" in result.output


@pytest.mark.asyncio
async def test_find_symbol_class(tmp_worktree):
    result = await memory_tools.find_symbol("Bar", tmp_worktree)
    assert result.ok
    assert "class Bar" in result.output


@pytest.mark.asyncio
async def test_find_symbol_not_found(tmp_worktree):
    result = await memory_tools.find_symbol("DoesNotExist", tmp_worktree)
    assert result.ok
    assert result.output == ""


class TestRegisterTools:
    """register_tools() -> merkezi registry entegrasyonu."""

    @pytest.fixture(autouse=True)
    def _clean_registry(self):
        from backend.tools import registry
        registry.unregister_all()
        yield
        registry.unregister_all()

    def test_registers_all_four_functions(self):
        from backend.tools import registry

        memory_tools.register_tools()
        for name in ("save_memory", "search_memory", "list_decisions", "find_symbol"):
            assert name in registry.TOOL_REGISTRY

    def test_researcher_can_save_memory(self):
        from backend.agents.roles import AgentRole
        from backend.tools import registry

        memory_tools.register_tools()
        assert AgentRole.RESEARCHER in registry.TOOL_REGISTRY["save_memory"].allowed_roles

    def test_pr_merge_has_no_memory_access(self):
        from backend.agents.roles import AgentRole
        from backend.tools import registry

        memory_tools.register_tools()
        for name in ("save_memory", "search_memory", "list_decisions", "find_symbol"):
            assert AgentRole.PR_MERGE not in registry.TOOL_REGISTRY[name].allowed_roles

    @pytest.mark.asyncio
    async def test_dispatch_tool_call_denies_pr_merge_search_memory(self):
        from backend.agents.roles import AgentRole
        from backend.tools import registry

        memory_tools.register_tools()
        result = await registry.dispatch_tool_call(AgentRole.PR_MERGE, "search_memory", {"query": "x"})
        assert not result.ok
        assert result.exit_code == 403
