"""Ortak tool-registration + rol bazlı yetki filtreleme arayüzü.

OpenAI function-calling / vLLM Hermes tool-call-parser şemasıyla uyumlu
(Qwen2.5-Coder-32B-Instruct-AWQ ile `--enable-auto-tool-choice --tool-call-parser hermes`).

İki katmanlı savunma:
1. Prompt katmanı — `tools_for_role()` sadece izinli araçları vLLM'e gösterir,
   model yetkisiz bir aracı listede hiç görmez.
2. Yürütme katmanı — `dispatch_tool_call()` sunucu tarafında rolü tekrar
   doğrular. Prompt filtresi atlanırsa (model halüsinasyonla izinsiz bir isim
   üretirse) burada kesin reddedilir. Hiçbir araç sadece katman 1'e güvenerek
   çalıştırılmaz.

Her yeni araç modülü (fs_tools, shell_tools, git_tools, web_tools,
security_tools, memory_tools, swarm_tools) kendi `ToolSpec`'lerini bu
modüldeki `register()` ile kaydeder. Path/cwd alan araçlar kendi path
kontrolünü yeniden yazmaz — `backend.tools.sandbox` deseni yeniden kullanılır.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from backend.agents.roles import AgentRole
from backend.tools.sandbox import ToolResult

ToolHandler = Callable[..., Awaitable[ToolResult]]


@dataclass(frozen=True)
class ToolSpec:
    name: str  # fonksiyon adı, openai "function.name" ile birebir aynı
    openai_schema: dict[str, Any]  # {"type":"function","function":{name,description,parameters}}
    handler: ToolHandler
    allowed_roles: frozenset[AgentRole]
    mutates_fs: bool = False
    requires_worktree: bool = True  # True ise handler'a worktree_root geçirilir
    passes_role: bool = False  # True ise handler'a çağıran rolün değeri (str) geçirilir

    def __post_init__(self) -> None:
        fn = self.openai_schema.get("function", {})
        if self.openai_schema.get("type") != "function" or fn.get("name") != self.name:
            raise ValueError(
                f"openai_schema, ToolSpec.name ile uyuşmuyor: {self.name!r}"
            )


TOOL_REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> None:
    """Bir aracı merkezi kayda ekler. Aynı isim iki kez kaydedilemez."""
    if spec.name in TOOL_REGISTRY:
        raise ValueError(f"Tool zaten kayıtlı: {spec.name}")
    TOOL_REGISTRY[spec.name] = spec


def unregister_all() -> None:
    """Sadece testler için: kaydı sıfırlar."""
    TOOL_REGISTRY.clear()


# Her araç modülü kendi fonksiyonlarını `register_tools()` ile buraya kaydeder.
# Uygulama başlangıcında (app.py lifespan) bu sırayla TEK SEFER çağrılır.
_TOOL_MODULE_NAMES = (
    "fs_tools",
    "shell_tools",
    "git_tools",
    "web_tools",
    "security_tools",
    "memory_tools",
    "swarm_tools",
    "local_exec_tools",
)


def register_all_tools() -> None:
    """Tüm araç modüllerinin `register_tools()`'unu çağırır (idempotent).

    TOOL_REGISTRY zaten doluysa (ör. testlerde veya reload sırasında ikinci
    çağrı) tekrar kayıt denemez — `register()` aynı ismi iki kez kaydetmeye
    çalışırsa ValueError fırlatır, bu yüzden burada önce kontrol edilir.
    """
    import importlib

    if TOOL_REGISTRY:
        return
    for module_name in _TOOL_MODULE_NAMES:
        module = importlib.import_module(f"backend.tools.{module_name}")
        module.register_tools()


def tools_for_role(role: AgentRole) -> list[dict[str, Any]]:
    """vLLM'e gönderilecek `tools=[...]` listesi.

    Role izni olmayan fonksiyon şemada hiç görünmez — model onu çağırmayı
    denemez bile (katman 1, savunma derinliğinin ilk adımı).
    """
    return [
        spec.openai_schema
        for spec in TOOL_REGISTRY.values()
        if role in spec.allowed_roles
    ]


async def dispatch_tool_call(
    role: AgentRole,
    name: str,
    args: dict[str, Any],
    worktree_root: str | None = None,
) -> ToolResult:
    """Bir tool-call'ı sunucu tarafında yetki doğrulayıp çalıştırır (katman 2).

    `dispatch_tool_call` tek başına yeterli güvenlik sınırıdır: `tools_for_role`
    atlanıp doğrudan çağrılsa bile burada rol kontrolü tekrar yapılır.
    """
    spec = TOOL_REGISTRY.get(name)
    if spec is None:
        return ToolResult(False, f"Bilinmeyen tool: {name}", 404)
    if role not in spec.allowed_roles:
        return ToolResult(False, f"Yetki reddedildi: {role.value} -> {name}", 403)
    call_args = dict(args)
    if spec.requires_worktree:
        call_args["worktree_root"] = worktree_root
    if spec.passes_role:
        call_args["role"] = role.value
    try:
        return await spec.handler(**call_args)
    except TypeError as e:
        return ToolResult(False, f"Geçersiz argümanlar ({name}): {e}", 400)
