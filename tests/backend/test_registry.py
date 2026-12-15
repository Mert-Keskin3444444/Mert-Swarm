"""backend/tools/registry.py — ortak tool-registration/yetki filtreleme testleri."""
import pytest

from backend.agents.roles import AgentRole
from backend.tools import registry
from backend.tools.sandbox import ToolResult


@pytest.fixture(autouse=True)
def _clean_registry():
    """Her test izole bir TOOL_REGISTRY ile çalışsın (global state testler arası sızmasın)."""
    registry.unregister_all()
    yield
    registry.unregister_all()


def _schema(name: str, **props) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"{name} açıklaması",
            "parameters": {"type": "object", "properties": props, "required": []},
        },
    }


async def _ok_handler(**kwargs) -> ToolResult:
    return ToolResult(True, "ok")


def test_register_rejects_name_schema_mismatch():
    """İsim/şema tutarsızlığı ToolSpec oluşturulurken (dataclass __post_init__) reddedilir."""
    with pytest.raises(ValueError):
        registry.ToolSpec(
            name="foo",
            openai_schema=_schema("bar"),
            handler=_ok_handler,
            allowed_roles=frozenset({AgentRole.H1}),
        )


def test_register_duplicate_name_raises():
    spec = registry.ToolSpec(
        name="dup",
        openai_schema=_schema("dup"),
        handler=_ok_handler,
        allowed_roles=frozenset({AgentRole.H1}),
    )
    registry.register(spec)
    with pytest.raises(ValueError):
        registry.register(spec)


def test_tools_for_role_filters_by_allowed_roles():
    registry.register(registry.ToolSpec(
        name="h1_only",
        openai_schema=_schema("h1_only"),
        handler=_ok_handler,
        allowed_roles=frozenset({AgentRole.H1}),
    ))
    registry.register(registry.ToolSpec(
        name="kk_and_h1",
        openai_schema=_schema("kk_and_h1"),
        handler=_ok_handler,
        allowed_roles=frozenset({AgentRole.H1, AgentRole.KK}),
    ))

    h1_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.H1)}
    kk_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.KK)}

    assert h1_names == {"h1_only", "kk_and_h1"}
    assert kk_names == {"kk_and_h1"}


@pytest.mark.asyncio
async def test_dispatch_tool_call_runs_allowed_role():
    async def handler(x: int, worktree_root: str | None = None) -> ToolResult:
        return ToolResult(True, str(x * 2))

    registry.register(registry.ToolSpec(
        name="double",
        openai_schema=_schema("double", x={"type": "integer"}),
        handler=handler,
        allowed_roles=frozenset({AgentRole.H1}),
        requires_worktree=False,
    ))
    result = await registry.dispatch_tool_call(AgentRole.H1, "double", {"x": 3})
    assert result.ok
    assert result.output == "6"


@pytest.mark.asyncio
async def test_dispatch_tool_call_denies_unauthorized_role_even_if_prompt_filter_bypassed():
    """Katman 2 testi: tools_for_role atlanıp isim doğrudan çağrılsa bile rol kontrolü tutmalı."""
    registry.register(registry.ToolSpec(
        name="h1_only",
        openai_schema=_schema("h1_only"),
        handler=_ok_handler,
        allowed_roles=frozenset({AgentRole.H1}),
    ))
    result = await registry.dispatch_tool_call(AgentRole.KK, "h1_only", {}, worktree_root="/tmp/x")
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_dispatch_tool_call_unknown_tool():
    result = await registry.dispatch_tool_call(AgentRole.H1, "nope", {})
    assert not result.ok
    assert result.exit_code == 404


@pytest.mark.asyncio
async def test_dispatch_tool_call_passes_worktree_root_when_required():
    captured = {}

    async def handler(worktree_root: str | None = None) -> ToolResult:
        captured["worktree_root"] = worktree_root
        return ToolResult(True, "done")

    registry.register(registry.ToolSpec(
        name="needs_tree",
        openai_schema=_schema("needs_tree"),
        handler=handler,
        allowed_roles=frozenset({AgentRole.H1}),
        requires_worktree=True,
    ))
    await registry.dispatch_tool_call(AgentRole.H1, "needs_tree", {}, worktree_root="/w/h1")
    assert captured["worktree_root"] == "/w/h1"


@pytest.mark.asyncio
async def test_dispatch_tool_call_omits_worktree_root_when_not_required():
    captured = {}

    async def handler(**kwargs) -> ToolResult:
        captured.update(kwargs)
        return ToolResult(True, "done")

    registry.register(registry.ToolSpec(
        name="no_tree",
        openai_schema=_schema("no_tree"),
        handler=handler,
        allowed_roles=frozenset({AgentRole.H1}),
        requires_worktree=False,
    ))
    await registry.dispatch_tool_call(AgentRole.H1, "no_tree", {}, worktree_root="/w/h1")
    assert "worktree_root" not in captured


@pytest.mark.asyncio
async def test_dispatch_tool_call_invalid_arguments_returns_400():
    async def handler(required_arg: str, worktree_root: str | None = None) -> ToolResult:
        return ToolResult(True, required_arg)

    registry.register(registry.ToolSpec(
        name="strict",
        openai_schema=_schema("strict"),
        handler=handler,
        allowed_roles=frozenset({AgentRole.H1}),
        requires_worktree=False,
    ))
    result = await registry.dispatch_tool_call(AgentRole.H1, "strict", {})
    assert not result.ok
    assert result.exit_code == 400
