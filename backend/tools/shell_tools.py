"""Kilitli komut çalıştırma ve arka plan servis yönetimi.

`sandbox.py`'den farkı: `run_command` burada HER ZAMAN bir `worktree_root`
ister ve `cwd`'nin o kökün dışına çıkmasına izin vermez (opsiyonel değil).
Path güvenliği için kendi kontrolümüzü yazmıyoruz — `sandbox.py`'deki
resolve()+relative_to() tabanlı `_is_within` doğrudan burada da kullanılır.

Ayrıca ajanların kendi yazdıkları sunucuyu başlatıp/durdurup log okuyabilmesi
için `start_service` / `stop_service` / `read_service_logs` / `service_status`
eklenir, ve ağır build/test komutlarının 4 kodcu arasında eşzamanlı patlamaması
için dosya kilidine dayalı basit bir `BuildSlot` semaforu sağlanır.
"""
import asyncio
import fcntl
import json
import os
import signal
import socket
import time
from pathlib import Path
from typing import Self

from backend.tools.sandbox import ToolResult, _is_within

_RUNTIME_DIRNAME = ".swarm_runtime"
_LOG_ROTATE_BYTES = 5 * 1024 * 1024  # 5MB


def _service_dir(worktree_root: str, name: str) -> Path:
    root = Path(worktree_root).resolve()
    return root / _RUNTIME_DIRNAME / "services" / name


def _pid_alive(pid: int | None) -> bool:
    """`pid` None/eksik/bozuk ise (ör. elle düzenlenmiş veya eski şema meta.json)
    `os.kill` TypeError fırlatır — bu, service_status/stop_service'i yakalanmamış
    bir istisnayla çökertiyordu. Böyle bir pid asla "canlı" sayılmaz."""
    if not isinstance(pid, int) or isinstance(pid, bool):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_meta(meta_file: Path) -> dict | None:
    if not meta_file.exists():
        return None
    try:
        return json.loads(meta_file.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def _tail(path: Path, lines: int) -> str:
    if not path.exists():
        return ""
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(content[-lines:])


def _rotate_log_if_needed(log_file: Path) -> None:
    if log_file.exists() and log_file.stat().st_size > _LOG_ROTATE_BYTES:
        rotated = log_file.with_suffix(log_file.suffix + ".1")
        rotated.unlink(missing_ok=True)
        log_file.replace(rotated)


def find_free_port(host: str = "127.0.0.1") -> int:
    """Rastgele boş bir TCP portu ayırıp döner (yarış koşulu minimal — bind anında seçilir)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


async def _find_free_port_tool(host: str = "127.0.0.1") -> ToolResult:
    """`find_free_port`'u registry/tool-calling arayüzüne uyarlar."""
    return ToolResult(True, str(find_free_port(host)))


async def _run_command_unlocked(
    cmd: list[str],
    cwd: str,
    timeout: int,
    env: dict[str, str] | None,
) -> ToolResult:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, **(env or {})},
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return ToolResult(False, f"Zaman aşımı ({timeout}s).", 124)
        output = stdout.decode("utf-8", errors="replace")
        return ToolResult(proc.returncode == 0, output, proc.returncode or 0)
    except FileNotFoundError as e:
        return ToolResult(False, str(e), 127)
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)


async def run_command(
    cmd: list[str],
    cwd: str,
    worktree_root: str,
    timeout: int = 120,
    env: dict[str, str] | None = None,
    heavy: bool = False,
) -> ToolResult:
    """Zaman aşımı korumalı, worktree dışına çıkamayan komut çalıştırma.

    `heavy=True` verilirse komut `BuildSlot` semaforuna girilmeden
    çalıştırılmaz — H1-H4'ün aynı anda çok sayıda ağır build/test komutu
    çalıştırıp makineyi boğmasını engeller (Y1 bulgusu: BuildSlot yazılmış
    ama hiçbir çağırandan kullanılmıyordu). Kilit, worktree'lerin ORTAK üst
    dizininde (`worktree_root`'un parent'ı — bkz. `WORKTREES_BASE`) tutulur,
    böylece 4 ajanın worktree'si farklı olsa da aynı semaforu paylaşırlar.
    """
    root = Path(worktree_root).resolve()
    cwd_path = Path(cwd)
    # Göreli bir `cwd` worktree_root'a göre çözülür (server process'inin
    # kendi cwd'sine göre DEĞİL) — aksi halde göreli yol öngörülemez/
    # güvensiz olur (H1 bulgusu, canlı testte model relative/hayali mutlak
    # yol denediğinde tutarsız sonuç). Mutlak bir `cwd` olduğu gibi çözülür.
    work_dir = (cwd_path if cwd_path.is_absolute() else root / cwd_path).resolve()
    if not _is_within(work_dir, root):
        return ToolResult(False, "cwd worktree dışı.", 1)
    resolved_cwd = str(work_dir)
    if not heavy:
        return await _run_command_unlocked(cmd, resolved_cwd, timeout, env)
    try:
        async with BuildSlot(str(root.parent)):
            return await _run_command_unlocked(cmd, resolved_cwd, timeout, env)
    except TimeoutError as e:
        return ToolResult(False, str(e), 124)


async def start_service(
    name: str,
    cmd: list[str],
    cwd: str,
    worktree_root: str,
    env: dict[str, str] | None = None,
    port: int | None = None,
    startup_timeout: int = 30,
) -> ToolResult:
    """Ajanın kendi yazdığı sunucuyu arka planda, kendi oturumunda (setsid) başlatır.

    PID/port/komut bilgisi `worktree_root/.swarm_runtime/services/<name>/meta.json`
    içine yazılır (backend yeniden başlasa bile orphan process tespiti yapılabilsin
    diye). Her isim için tek aktif örnek desteklenir; aynı isimle ikinci bir
    `start_service` çağrısı, önceki durdurulmadan reddedilir.

    Uzun ömürlü servisler `communicate()` ile beklenmez (bu `sandbox.run_command`
    deseni servisler için uygun değil) — süreç arkaya bırakılır ve `port`
    verildiyse port açılana kadar kısa aralıklarla "fire-and-health-poll" ile
    yoklanır.
    """
    root = Path(worktree_root).resolve()
    cwd_path = Path(cwd)
    # bkz. run_command: göreli `cwd` worktree_root'a göre çözülür.
    work_dir = (cwd_path if cwd_path.is_absolute() else root / cwd_path).resolve()
    if not _is_within(work_dir, root):
        return ToolResult(False, "cwd worktree dışı.", 1)
    resolved_cwd = str(work_dir)

    svc_dir = _service_dir(worktree_root, name)
    svc_dir.mkdir(parents=True, exist_ok=True)
    meta_file = svc_dir / "meta.json"
    log_file = svc_dir / "service.log"

    existing = _read_meta(meta_file)
    if existing and _pid_alive(existing.get("pid", -1)):
        return ToolResult(False, f"'{name}' zaten çalışıyor (pid {existing['pid']}).", 1)

    _rotate_log_if_needed(log_file)

    log_fh = open(log_file, "ab")  # noqa: SIM115, ASYNC230 — fd child'a devredilip kapatılıyor
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=resolved_cwd,
            stdout=log_fh,
            stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, **(env or {})},
            start_new_session=True,  # setsid: killpg ile tüm çocuk süreçler (npm->node) öldürülebilsin
        )
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, str(e), 1)
    finally:
        log_fh.close()

    meta_file.write_text(
        json.dumps({"pid": proc.pid, "port": port, "cmd": cmd, "started_at": time.time()}),
        encoding="utf-8",
    )

    if port is not None:
        deadline = time.monotonic() + startup_timeout
        up = False
        while time.monotonic() < deadline:
            if not _pid_alive(proc.pid):
                break
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    up = True
                    break
            await asyncio.sleep(0.5)
        if not up:
            tail = _tail(log_file, 50)
            if not _pid_alive(proc.pid):
                meta_file.unlink(missing_ok=True)
                return ToolResult(False, f"'{name}' başlatılamadı, süreç sonlandı.\n{tail}", 1)
            return ToolResult(
                False, f"'{name}' port {port} üzerinde {startup_timeout}s içinde açılmadı.\n{tail}", 1
            )
    else:
        await asyncio.sleep(0.3)
        if not _pid_alive(proc.pid):
            tail = _tail(log_file, 50)
            meta_file.unlink(missing_ok=True)
            return ToolResult(False, f"'{name}' başlatılamadı.\n{tail}", 1)

    return ToolResult(True, f"'{name}' başlatıldı (pid {proc.pid}).")


async def stop_service(name: str, worktree_root: str, timeout: int = 10) -> ToolResult:
    """Servis sürecini (ve tüm çocuklarını) SIGTERM ile durdurur, yanıt vermezse SIGKILL uygular."""
    svc_dir = _service_dir(worktree_root, name)
    meta_file = svc_dir / "meta.json"
    meta = _read_meta(meta_file)
    if meta is None:
        return ToolResult(False, f"'{name}' için kayıt yok.", 1)
    pid = meta.get("pid")

    if not _pid_alive(pid):
        meta_file.unlink(missing_ok=True)
        return ToolResult(True, f"'{name}' zaten durmuş.")

    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except ProcessLookupError:
        meta_file.unlink(missing_ok=True)
        return ToolResult(True, f"'{name}' zaten durmuş.")
    except PermissionError as e:
        return ToolResult(False, str(e), 1)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _pid_alive(pid):
        await asyncio.sleep(0.2)

    if _pid_alive(pid):
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        await asyncio.sleep(0.2)

    meta_file.unlink(missing_ok=True)
    return ToolResult(True, f"'{name}' durduruldu.")


async def service_status(name: str, worktree_root: str) -> ToolResult:
    """Kayıtlı meta'ya göre servis çalışıyor mu kontrol eder; orphan kaydı varsa temizler."""
    svc_dir = _service_dir(worktree_root, name)
    meta_file = svc_dir / "meta.json"
    meta = _read_meta(meta_file)
    if meta is None:
        return ToolResult(False, f"'{name}' için kayıt yok.", 1)
    if not _pid_alive(meta.get("pid")):
        meta_file.unlink(missing_ok=True)
        return ToolResult(False, f"'{name}' kayıtlıydı ama çalışmıyor (orphan kayıt temizlendi).", 1)
    return ToolResult(True, json.dumps(meta))


async def read_service_logs(name: str, worktree_root: str, lines: int = 200) -> ToolResult:
    """Servisin log dosyasından son `lines` satırı döner."""
    svc_dir = _service_dir(worktree_root, name)
    log_file = svc_dir / "service.log"
    if not log_file.exists():
        return ToolResult(False, f"'{name}' için log kaydı yok.", 1)
    return ToolResult(True, _tail(log_file, lines))


class BuildSlot:
    """Flock tabanlı basit sayma semaforu.

    4 kodcunun (H1-H4) aynı repo kökünde eşzamanlı ağır build/test komutu
    çalıştırıp makineyi boğmaması için `max_concurrent` kadar slot dosyası
    üzerinde kilit yarışı yapar. Kullanım::

        async with BuildSlot(repo_root, max_concurrent=2):
            result = await run_command([...], cwd=..., worktree_root=...)
    """

    def __init__(
        self,
        root: str,
        max_concurrent: int = 2,
        timeout: int = 1800,
        poll_interval: float = 1.0,
    ):
        self._lock_dir = Path(root).resolve() / _RUNTIME_DIRNAME / "locks" / "build"
        self._max = max_concurrent
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._fh = None

    async def __aenter__(self) -> Self:
        self._lock_dir.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self._timeout
        while True:
            for i in range(self._max):
                slot_path = self._lock_dir / f"slot_{i}.lock"
                fh = open(slot_path, "w")  # noqa: SIM115, ASYNC230 — kilit elde edilirse __aexit__'te kapanır
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._fh = fh
                    return self
                except BlockingIOError:
                    fh.close()
            if time.monotonic() > deadline:
                raise TimeoutError(f"{self._max} build slotunun hepsi dolu ({self._timeout}s).")
            await asyncio.sleep(self._poll_interval)

    async def __aexit__(self, *exc_info) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None


def register_tools() -> None:
    """shell_tools fonksiyonlarını merkezi registry'ye kaydeder.

    `worktree_root` hiçbir şemada model parametresi olarak YER ALMAZ:
    `requires_worktree=True` ile `dispatch_tool_call` tarafından sunucu
    tarafında enjekte edilir (katman 1+2 savunma — model kendi worktree'si
    dışına asla bir kök seçemez).

    `run_command` / `start_service` / `stop_service` rastgele komut çalıştırıp
    süreç başlatabildiği için sadece kod yazan kodcu rollerine (H1-H4) açılır.
    KK ve Hata Ayıklayıcı gibi denetim rolleri shell_tools modülüne salt-okunur
    erişimle sınırlı kalır: sadece `read_service_logs` / `service_status`
    görebilirler (Yönetici 2 notu — ince taneli kısıt burada, ToolSpec
    kaydında uygulanır).
    """
    from backend.agents.roles import AGENTS, AgentRole
    from backend.tools.registry import ToolSpec, register

    module_roles = frozenset(
        role for role, defn in AGENTS.items() if "shell_tools" in defn.allowed_tool_roles
    )
    write_roles = frozenset({AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4}) & module_roles

    register(ToolSpec(
        name="run_command",
        openai_schema={
            "type": "function",
            "function": {
                "name": "run_command",
                "description": "Kendi worktree'nde bir kabuk komutu çalıştırır (zaman aşımlı, stdout+stderr birleşik).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "cmd": {"type": "array", "items": {"type": "string"}},
                        "cwd": {
                            "type": "string",
                            "description": (
                                "Worktree içindeki çalışma dizininin MUTLAK yolu "
                                "(ör. '/workspace/worktrees/h1/backend'). HER ZAMAN "
                                "mutlak yol ver — göreli yol (ör. './src') server "
                                "process'inin cwd'sine göre çözülür, worktree'ye göre "
                                "değil, bu yüzden öngörülemez/güvensizdir."
                            ),
                        },
                        "timeout": {"type": "integer", "default": 120},
                        "env": {"type": "object", "description": "Ek ortam değişkenleri."},
                        "heavy": {
                            "type": "boolean",
                            "default": False,
                            "description": "True ise build/test semaforuna girer (eşzamanlı ağır komut sayısını sınırlar).",
                        },
                    },
                    "required": ["cmd", "cwd"],
                },
            },
        },
        handler=run_command,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="start_service",
        openai_schema={
            "type": "function",
            "function": {
                "name": "start_service",
                "description": "Kendi yazdığın bir sunucuyu/servisi arka planda başlatır (setsid), opsiyonel port yoklamasıyla.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "cmd": {"type": "array", "items": {"type": "string"}},
                        "cwd": {
                            "type": "string",
                            "description": (
                                "Worktree içindeki çalışma dizininin MUTLAK yolu "
                                "(ör. '/workspace/worktrees/h1/backend'). HER ZAMAN "
                                "mutlak yol ver — göreli yol (ör. './src') server "
                                "process'inin cwd'sine göre çözülür, worktree'ye göre "
                                "değil, bu yüzden öngörülemez/güvensizdir."
                            ),
                        },
                        "env": {"type": "object"},
                        "port": {"type": "integer"},
                        "startup_timeout": {"type": "integer", "default": 30},
                    },
                    "required": ["name", "cmd", "cwd"],
                },
            },
        },
        handler=start_service,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="stop_service",
        openai_schema={
            "type": "function",
            "function": {
                "name": "stop_service",
                "description": "İsimle başlatılmış bir servisi SIGTERM/SIGKILL ile durdurur.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "timeout": {"type": "integer", "default": 10},
                    },
                    "required": ["name"],
                },
            },
        },
        handler=stop_service,
        allowed_roles=write_roles,
    ))
    register(ToolSpec(
        name="read_service_logs",
        openai_schema={
            "type": "function",
            "function": {
                "name": "read_service_logs",
                "description": "Bir servisin log dosyasından son N satırı okur.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "lines": {"type": "integer", "default": 200},
                    },
                    "required": ["name"],
                },
            },
        },
        handler=read_service_logs,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="service_status",
        openai_schema={
            "type": "function",
            "function": {
                "name": "service_status",
                "description": "Bir servisin çalışıp çalışmadığını (pid/port/komut) kontrol eder.",
                "parameters": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                },
            },
        },
        handler=service_status,
        allowed_roles=module_roles,
    ))
    register(ToolSpec(
        name="find_free_port",
        openai_schema={
            "type": "function",
            "function": {
                "name": "find_free_port",
                "description": (
                    "Şu an boşta olan bir TCP portu ayırıp döner — kendi servisini "
                    "başlatmadan önce sabit bir port numarası uydurmak yerine bunu "
                    "çağır (aksi halde H1-H4 aynı sabit portu seçip çakışabilir)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "default": "127.0.0.1"},
                    },
                    "required": [],
                },
            },
        },
        handler=_find_free_port_tool,
        allowed_roles=write_roles,
        requires_worktree=False,
    ))
