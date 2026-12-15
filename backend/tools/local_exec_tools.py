"""local_exec_tools.py — kullanıcının kendi Windows PC'sinde dosya/komut işlemleri.

Mert'in açık onayı (2026-12-15, "Seçenek C — bu benim kendi kişisel Windows
bilgisayarım ve kendi lokal ajanım"): local_fs_read/write/delete +
local_run_command TAM erişimli, tek sınır C:\\Windows/System32. O sınır
Electron main.js tarafında uygulanır (backend bunu DOĞRULAMAZ, sadece isteği
iletir) — bu modülün RunPod backend'inden kullanıcının gerçek PC'sine hiçbir
doğrudan ağ/dosya erişimi yoktur.

Backend bu 4 aracı DOĞRUDAN çalıştırmaz: bağlı masaüstü istemcisine WebSocket
üzerinden bir `local_exec_request` mesajı gönderir (korelasyon `id`'li),
karşılığında aynı `id`'yi taşıyan bir `local_exec_result` mesajı bekler.
`set_sender()` ile app.py'nin lifespan'ı, WS'ye yayın yapan `broadcast()`
fonksiyonunu bu modüle bağlar (diğer modüllerdeki `set_engine()` deseniyle
aynı: import zamanında henüz var olmayan bir bağımlılığa runtime referans).
`app.py`'nin `/ws` alıcısı, gelen bir `local_exec_result` mesajını
`resolve_result()`'a iletir.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from backend.tools.sandbox import ToolResult

LOCAL_EXEC_TIMEOUT = float(os.getenv("MERT_SWARM_LOCAL_EXEC_TIMEOUT", "120"))
_AUDIT_LOG = Path(
    os.getenv("MERT_SWARM_WORKSPACE", "/workspace/mert-swarm")
) / ".swarm_runtime" / "local_exec_audit.log"

_sender: Callable[[dict[str, Any]], Awaitable[None]] | None = None
_has_client: Callable[[], bool] | None = None
_pending: dict[str, asyncio.Future] = {}


def set_sender(sender: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
    """app.py lifespan'ında, WS'ye yayın yapan `broadcast()` ile çağrılır."""
    global _sender
    _sender = sender


def set_client_checker(checker: Callable[[], bool] | None) -> None:
    """app.py lifespan'ında, en az bir `/ws` istemcisi bağlı mı diye bakan bir
    fonksiyonla çağrılır (ör. `lambda: bool(_ws_clients)`).

    `broadcast()` bağlı istemci yoksa sessizce hiçbir şey yapmaz (status_update
    yayınları için doğru davranış) — ama local_exec için YANLIŞ: istemci hiç
    bağlı değilken bir istek gönderip `LOCAL_EXEC_TIMEOUT` (120sn) boyunca
    yanıt beklemek, kullanıcıya/ajana gereksiz uzun bir blokaj olarak yansır.
    Bu kontrol, `_sender is None` kontrolünün yakalayamadığı (lifespan'da
    `set_sender` HER ZAMAN çağrılır, bağlı istemci olsun olmasın) o boşluğu
    kapatır — istemci yoksa hemen başarısız olunur.
    """
    global _has_client
    _has_client = checker


def cancel_all_pending(reason: str = "Masaüstü istemci bağlantısı kesildi.") -> int:
    """`/ws` bağlantısı koparsa (app.py'nin websocket_endpoint `finally` bloğu)
    çağrılır: hâlâ bekleyen tüm local_exec isteklerini hemen başarısız kılar,
    böylece `LOCAL_EXEC_TIMEOUT` (120sn) dolana kadar beklenmez. Döndürülen
    sayı, iptal edilen bekleyen istek sayısıdır (testte doğrulanır)."""
    cancelled = 0
    for future in list(_pending.values()):
        if not future.done():
            future.set_result({"ok": False, "error": reason})
            cancelled += 1
    return cancelled


def resolve_result(message: dict[str, Any]) -> bool:
    """app.py'nin `/ws` alıcısı bir `local_exec_result` mesajı gördüğünde
    çağırır. Bekleyen eşleşen bir istek varsa sonucu ona iletip True döner,
    yoksa (zaten zaman aşımına uğramış/bilinmeyen id) False döner."""
    future = _pending.get(message.get("id"))
    if future is None or future.done():
        return False
    future.set_result(message)
    return True


def _audit(role: str, op: str, detail: str, ok: bool) -> None:
    """Her local_exec çağrısını (rol/işlem/hedef/zaman damgası) diske yazar —
    içerik (dosya içeriği) ASLA loglanmaz, sadece yol/komut metni."""
    try:
        _AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\t{role}\t{op}\t{ok}\t{detail}\n"
        with _AUDIT_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass  # audit log yazılamaması asıl işlemi engellemesin


async def _send_and_wait(op: str, role: str, detail: str, **fields: Any) -> ToolResult:
    if _sender is None or (_has_client is not None and not _has_client()):
        return ToolResult(False, "local_exec kanalı hazır değil (masaüstü istemci bağlı değil).", 503)
    req_id = str(uuid.uuid4())
    future: asyncio.Future = asyncio.get_running_loop().create_future()
    _pending[req_id] = future
    message = {"type": "local_exec_request", "id": req_id, "op": op, **fields}
    try:
        await _sender(message)
        try:
            result = await asyncio.wait_for(future, timeout=LOCAL_EXEC_TIMEOUT)
        except TimeoutError:
            _audit(role, op, detail, False)
            return ToolResult(False, "Masaüstü istemci zamanında yanıt vermedi.", 504)
    finally:
        _pending.pop(req_id, None)

    ok = bool(result.get("ok"))
    _audit(role, op, detail, ok)
    if not ok:
        return ToolResult(False, result.get("error") or "Bilinmeyen local_exec hatası.", 502)
    return ToolResult(True, json.dumps(result.get("data") or {}, ensure_ascii=False))


async def local_fs_read(path: str, role: str = "") -> ToolResult:
    return await _send_and_wait("fs_read", role, path, path=path)


async def local_fs_write(path: str, content: str, role: str = "") -> ToolResult:
    content_b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
    return await _send_and_wait("fs_write", role, path, path=path, content_b64=content_b64)


async def local_fs_delete(path: str, role: str = "") -> ToolResult:
    return await _send_and_wait("fs_delete", role, path, path=path)


async def local_run_command(command: str, cwd: str | None = None, role: str = "") -> ToolResult:
    detail = f"{command!r} (cwd={cwd})" if cwd else repr(command)
    return await _send_and_wait("run_command", role, detail, command=command, cwd=cwd)


def register_tools() -> None:
    """local_exec fonksiyonlarını merkezi registry'ye kaydeder.

    Y2'nin mimarisi: sadece Koordinatör + H1-H4 + Hata Ayıklayıcı erişebilir
    (Y1/Y2/KK/PR&Merge/Araştırmacı KESİNLİKLE dahil değil — bu roller koda/PC'ye
    dokunmaz, sadece denetim/karar verir). `requires_worktree=False`: bu araçlar
    RunPod worktree'si değil, kullanıcının gerçek PC yollarıyla çalışır.
    """
    from backend.agents.roles import AgentRole
    from backend.tools.registry import ToolSpec, register

    local_exec_roles = frozenset({
        AgentRole.COORDINATOR, AgentRole.H1, AgentRole.H2, AgentRole.H3,
        AgentRole.H4, AgentRole.DEBUGGER,
    })

    register(ToolSpec(
        name="local_fs_read",
        openai_schema={
            "type": "function",
            "function": {
                "name": "local_fs_read",
                "description": (
                    "Kullanıcının kendi Windows bilgisayarındaki bir dosyayı okur "
                    "(RunPod worktree'si DEĞİL, gerçek PC yolu — ör. 'C:\\Users\\mert\\Desktop\\not.txt')."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        handler=local_fs_read,
        allowed_roles=local_exec_roles,
        requires_worktree=False,
        passes_role=True,
    ))
    register(ToolSpec(
        name="local_fs_write",
        openai_schema={
            "type": "function",
            "function": {
                "name": "local_fs_write",
                "description": (
                    "Kullanıcının kendi Windows bilgisayarında bir dosya yazar/üzerine yazar "
                    "(gerçek PC yolu, worktree sınırı yok — C:\\Windows hariç)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        handler=local_fs_write,
        allowed_roles=local_exec_roles,
        requires_worktree=False,
        mutates_fs=True,
        passes_role=True,
    ))
    register(ToolSpec(
        name="local_fs_delete",
        openai_schema={
            "type": "function",
            "function": {
                "name": "local_fs_delete",
                "description": (
                    "Kullanıcının kendi Windows bilgisayarında bir dosyayı siler "
                    "(gerçek PC yolu, worktree sınırı yok — C:\\Windows hariç, GERİ ALINAMAZ)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        handler=local_fs_delete,
        allowed_roles=local_exec_roles,
        requires_worktree=False,
        mutates_fs=True,
        passes_role=True,
    ))
    register(ToolSpec(
        name="local_run_command",
        openai_schema={
            "type": "function",
            "function": {
                "name": "local_run_command",
                "description": (
                    "Kullanıcının kendi Windows bilgisayarında bir terminal komutu çalıştırır "
                    "(gerçek PC, worktree sandbox'ı DEĞİL — C:\\Windows/System32 hariç her yerde çalışabilir)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "cwd": {"type": "string"},
                    },
                    "required": ["command"],
                },
            },
        },
        handler=local_run_command,
        allowed_roles=local_exec_roles,
        requires_worktree=False,
        mutates_fs=True,
        passes_role=True,
    ))
