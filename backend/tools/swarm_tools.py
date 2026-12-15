"""Ajanlar arası görev tahtası ve mesajlaşma — swarm orkestrasyonu.

`create_task`/`update_task`/`send_agent_message`/`read_agent_inbox` ince
sargılardır (backend/db/database.py üzerinde); `request_qa_review` bir görevi
'review' durumuna çekip Kalite Kontrol'e (KK) mesaj gönderir. `delegate_to_agent`
görevi başka bir ajana devredip `SwarmEngine.dispatch()` üzerinden senkron
çalıştırır.

`delegate_to_agent`, import zamanında henüz var olmayan bir `SwarmEngine`
örneğine ihtiyaç duyar. Bu yüzden `register_tools()` bir engine parametresi
almaz (diğer modüllerle aynı imza) — bunun yerine `set_engine()` ile
app.py'nin lifespan'ı SwarmEngine oluşturulduğunda modül seviyesinde bir
referans bırakır; `delegate_to_agent` bu referansı sadece çağrı anında okur.
"""
from __future__ import annotations

from typing import Any

from backend.agents.roles import AgentRole
from backend.db import database as db
from backend.tools.sandbox import ToolResult

_VALID_STATUSES = frozenset({"pending", "running", "review", "done", "failed"})
_engine_ref: Any = None


def set_engine(engine: Any) -> None:
    """app.py lifespan'ında SwarmEngine oluşturulduktan sonra çağrılır."""
    global _engine_ref
    _engine_ref = engine


def _parse_role(value: str) -> AgentRole | None:
    try:
        return AgentRole(value)
    except ValueError:
        return None


async def create_task(agent: str, title: str, payload: dict | None = None) -> ToolResult:
    """Belirtilen ajana yeni bir görev oluşturur, görev id'sini döner."""
    role = _parse_role(agent)
    if role is None:
        return ToolResult(False, f"Bilinmeyen rol: {agent}", 400)
    task_id = await db.create_task(role.value, title, payload)
    return ToolResult(True, task_id)


async def update_task(task_id: str, status: str, result: str | None = None) -> ToolResult:
    """Bir görevin durumunu günceller (pending/running/review/done/failed)."""
    if status not in _VALID_STATUSES:
        return ToolResult(False, f"Geçersiz durum: {status} (izinli: {sorted(_VALID_STATUSES)})", 400)
    await db.update_task(task_id, status, result)
    return ToolResult(True, f"Görev güncellendi: {task_id} -> {status}")


async def delegate_to_agent(agent: str, prompt: str) -> ToolResult:
    """Görevi başka bir ajana devreder ve SwarmEngine üzerinden senkron çalıştırır.

    `SwarmEngine.dispatch()` bir delegasyon döngüsünü (A->B->A) kilitlenmeden
    önce `DelegationCycleError` ile, beklenmeyen bir takılmayı ise
    `asyncio.TimeoutError` ile raporlar — ikisi de burada temiz bir
    `ToolResult` hatasına dönüşür, model veya çağıran ajan asla asılı kalmaz.
    """
    role = _parse_role(agent)
    if role is None:
        return ToolResult(False, f"Bilinmeyen rol: {agent}", 400)
    if _engine_ref is None:
        return ToolResult(False, "SwarmEngine henüz başlatılmadı (set_engine çağrılmadı).", 1)
    try:
        reply = await _engine_ref.dispatch(role, prompt)
        return ToolResult(True, reply)
    except TimeoutError:
        return ToolResult(False, f"Delegasyon zaman aşımına uğradı: {agent}", 504)
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def send_agent_message(from_agent: str, to_agent: str, content: str) -> ToolResult:
    """Bir ajandan diğerine mesaj gönderir (okunana kadar kuyrukta kalır)."""
    if _parse_role(from_agent) is None:
        return ToolResult(False, f"Bilinmeyen rol: {from_agent}", 400)
    to_role = _parse_role(to_agent)
    if to_role is None:
        return ToolResult(False, f"Bilinmeyen rol: {to_agent}", 400)
    await db.send_message(from_agent, to_role.value, content)
    return ToolResult(True, f"Mesaj gönderildi: {from_agent} -> {to_role.value}")


async def read_agent_inbox(agent: str) -> ToolResult:
    """Bir ajanın okunmamış mesajlarını döner (okunduğunda işaretlenir)."""
    role = _parse_role(agent)
    if role is None:
        return ToolResult(False, f"Bilinmeyen rol: {agent}", 400)
    messages = await db.get_pending_messages(role.value)
    if not messages:
        return ToolResult(True, "Gelen kutusu boş.")
    lines = [f"[{m['from_agent']} -> {m['to_agent']}] {m['content']}" for m in messages]
    return ToolResult(True, "\n".join(lines))


async def request_qa_review(task_id: str, from_agent: str, summary: str) -> ToolResult:
    """Bir görevi Kalite Kontrol (KK) incelemesine gönderir: durumu 'review'
    yapar ve KK'nin gelen kutusuna özet bırakır."""
    if _parse_role(from_agent) is None:
        return ToolResult(False, f"Bilinmeyen rol: {from_agent}", 400)
    await db.update_task(task_id, "review", summary)
    await db.send_message(from_agent, AgentRole.KK.value, f"QA incelemesi istendi — görev {task_id}: {summary}")
    return ToolResult(True, f"QA incelemesi istendi: {task_id}")


def register_tools() -> None:
    """Tüm swarm_tools fonksiyonlarını merkezi registry'ye kaydeder.

    Rol matrisi (Yönetici 2 notu, swarm_tools sütunu):
    - H1-H4 + GM/Y1/Y2/Koordinatör: tam erişim (tüm 6 fonksiyon).
    - KK: sadece `update_task` + `request_qa_review` (denetim akışı).
    - PR&Merge: sadece `update_task`.
    - Hata Ayıklayıcı + Araştırmacı: sadece mesajlaşma
      (`send_agent_message` + `read_agent_inbox`).
    """
    from backend.tools.registry import ToolSpec, register

    full = frozenset({
        AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4,
        AgentRole.GM, AgentRole.Y1, AgentRole.Y2, AgentRole.COORDINATOR,
    })
    messaging = full | {AgentRole.DEBUGGER, AgentRole.RESEARCHER}
    update_task_roles = full | {AgentRole.KK, AgentRole.PR_MERGE}
    request_qa_roles = full | {AgentRole.KK}

    register(ToolSpec(
        name="create_task",
        openai_schema={
            "type": "function",
            "function": {
                "name": "create_task",
                "description": "Belirtilen ajana yeni bir görev oluşturur.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent": {"type": "string", "description": "Hedef ajan rolü (AgentRole değeri)."},
                        "title": {"type": "string"},
                        "payload": {"type": "object"},
                    },
                    "required": ["agent", "title"],
                },
            },
        },
        handler=create_task,
        allowed_roles=full,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="update_task",
        openai_schema={
            "type": "function",
            "function": {
                "name": "update_task",
                "description": "Bir görevin durumunu günceller (pending/running/review/done/failed).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "task_id": {"type": "string"},
                        "status": {"type": "string", "enum": sorted(_VALID_STATUSES)},
                        "result": {"type": "string"},
                    },
                    "required": ["task_id", "status"],
                },
            },
        },
        handler=update_task,
        allowed_roles=update_task_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="delegate_to_agent",
        openai_schema={
            "type": "function",
            "function": {
                "name": "delegate_to_agent",
                "description": "Görevi başka bir ajana devredip SwarmEngine üzerinden senkron çalıştırır, yanıtı döner.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent": {"type": "string"},
                        "prompt": {"type": "string"},
                    },
                    "required": ["agent", "prompt"],
                },
            },
        },
        handler=delegate_to_agent,
        allowed_roles=full,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="send_agent_message",
        openai_schema={
            "type": "function",
            "function": {
                "name": "send_agent_message",
                "description": "Bir ajandan diğerine mesaj gönderir.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "from_agent": {"type": "string"},
                        "to_agent": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["from_agent", "to_agent", "content"],
                },
            },
        },
        handler=send_agent_message,
        allowed_roles=messaging,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="read_agent_inbox",
        openai_schema={
            "type": "function",
            "function": {
                "name": "read_agent_inbox",
                "description": "Bir ajanın okunmamış mesajlarını döner.",
                "parameters": {
                    "type": "object",
                    "properties": {"agent": {"type": "string"}},
                    "required": ["agent"],
                },
            },
        },
        handler=read_agent_inbox,
        allowed_roles=messaging,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="request_qa_review",
        openai_schema={
            "type": "function",
            "function": {
                "name": "request_qa_review",
                "description": "Bir görevi Kalite Kontrol incelemesine gönderir.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "task_id": {"type": "string"},
                        "from_agent": {"type": "string"},
                        "summary": {"type": "string"},
                    },
                    "required": ["task_id", "from_agent", "summary"],
                },
            },
        },
        handler=request_qa_review,
        allowed_roles=request_qa_roles,
        requires_worktree=False,
    ))
