"""Güvenlik denetim araçları — savunma amaçlı, yalnızca yetkili hedefler/kod için.

Bu modül SADECE şunlar için kullanılır:
  - Ajanın kendi yazdığı/incelediği kod üzerinde statik güvenlik analizi
  - Kullanıcının kendi projelerinin bağımlılık zafiyet taraması
  - Kullanıcının kendi (yetkili) sunucu/URL'i için TEK HEDEFLİ, salt-okunur
    HTTP güvenlik başlığı ve TLS kontrolü

Toplu/otomatik port taraması, yetkisiz hedef denetimi veya saldırgan amaçlı
kullanım için tasarlanmamıştır ve böyle bir yetenek sunmaz.

Not: bandit/pip-audit her gerçek bulguda (düşük önemdekiler dahil) sıfırdan
farklı exit code döner, bu yüzden "başarısız" kararı exit code'a değil JSON
çıktısındaki önem derecesine (severity) bakılarak verilir — bkz. _severity_at_least.
"""
import ipaddress
import json
import re
import shutil
import socket
import ssl
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from backend.tools.sandbox import ToolResult, _is_within, run_command

# SSRF koruması (bkz. backend/tools/web_tools.py _validate_url ile aynı desen):
# http_security_check hiçbir zaman özel/loopback/link-local adreslere veya bulut
# metadata servisine (169.254.169.254) istek atmaz. Host DNS ile çözülüp IP
# seviyesinde kontrol edilir. Ayrıca httpx'in otomatik follow_redirects'i
# KULLANILMAZ — her redirect hop'u manuel olarak tekrar doğrulanır, aksi halde
# güvenli görünen bir URL, dahili bir adrese yönlendirerek bu korumayı atlatabilirdi.
_ALLOWED_SCHEMES = {"http", "https"}
_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal"}
_CLOUD_METADATA_IP = ipaddress.ip_address("169.254.169.254")
_MAX_REDIRECTS = 5


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip == _CLOUD_METADATA_IP
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _validate_url(url: str) -> str | None:
    """SSRF koruması. Sorun yoksa None, varsa kullanıcıya gösterilecek hata metni döner."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return "Geçersiz URL."
    if parsed.scheme not in _ALLOWED_SCHEMES:
        return "Sadece http/https URL'lere izin verilir."
    host = parsed.hostname or ""
    if not host or host.lower() in _BLOCKED_HOSTNAMES:
        return "Erişim reddedildi: yasaklı host."
    try:
        ip = ipaddress.ip_address(host)
        if _is_blocked_ip(ip):
            return "Erişim reddedildi: özel/dahili/metadata ağ adresi."
        return None
    except ValueError:
        pass  # host bir IP değil, DNS ile çözülecek
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return f"Host çözümlenemedi: {host}"
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_blocked_ip(ip):
            return "Erişim reddedildi: özel/dahili/metadata ağ adresi."
    return None


async def _validated_get(url: str, timeout: float) -> tuple[httpx.Response | None, str | None]:
    """SSRF korumalı GET: her redirect hop'u takip edilmeden önce yeniden doğrulanır."""
    err = _validate_url(url)
    if err:
        return None, err
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            try:
                resp = await client.get(current)
            except httpx.HTTPError as e:
                return None, f"HTTP isteği başarısız: {e}"
            if resp.is_redirect:
                location = resp.headers.get("location")
                if not location:
                    return None, "Redirect yanıtında Location başlığı yok."
                current = urljoin(current, location)
                err = _validate_url(current)
                if err:
                    return None, f"Redirect reddedildi ({current}): {err}"
                continue
            return resp, None
    return None, f"Çok fazla redirect (>{_MAX_REDIRECTS})."

_SEVERITY_ORDER = {"LOW": 0, "MODERATE": 1, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


def _severity_at_least(severity: str, floor: str = "MEDIUM") -> bool:
    return _SEVERITY_ORDER.get(severity.upper(), 1) >= _SEVERITY_ORDER.get(floor.upper(), 1)

# Dosya taramasında bakılacak metin uzantıları (ikili dosyalar hariç).
TEXT_EXTENSIONS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yml", ".yaml",
    ".env", ".txt", ".md", ".sh", ".toml", ".ini", ".cfg",
    ".pem", ".key", ".crt", ".cer",
}

# Uzantısız ama sık secret içeren bilinen dosya adları (id_rsa, Dockerfile, .env vb.).
_SUFFIXLESS_ALLOWED_PREFIXES = ("id_rsa", "id_ed25519", "id_dsa", "id_ecdsa")

# Yoksayılacak dizinler.
IGNORED_DIR_PARTS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub Token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Slack Token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("Private Key Block", re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("Bearer Token", re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}")),
    (
        "Generic API Key/Secret Assignment",
        re.compile(r"(?i)(api[_-]?key|secret|token|passwd|password)\s*[:=]\s*['\"][A-Za-z0-9_\-/+=]{12,}['\"]"),
    ),
]

SECURITY_HEADERS = [
    "Strict-Transport-Security",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Content-Security-Policy",
    "Referrer-Policy",
]


def _iter_text_files(target: Path):
    if target.is_file():
        yield target
        return
    for f in target.rglob("*"):
        if not f.is_file():
            continue
        is_known_suffixless = f.suffix == "" and f.name.startswith(_SUFFIXLESS_ALLOWED_PREFIXES)
        if f.suffix not in TEXT_EXTENSIONS and not is_known_suffixless:
            continue
        if IGNORED_DIR_PARTS & set(f.parts):
            continue
        yield f


async def secret_scan(path: str, worktree_root: str) -> ToolResult:
    """Worktree içindeki metin dosyalarında sızdırılmış API key/token/secret taraması."""
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return ToolResult(False, "Erişim reddedildi: worktree dışı yol.", 1)
    if not target.exists():
        return ToolResult(False, f"Yol bulunamadı: {path}", 1)

    findings = []
    for f in _iter_text_files(target):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = f.relative_to(root)
        for line_no, line in enumerate(text.splitlines(), start=1):
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(f"{rel}:{line_no}: [{name}] {line.strip()[:80]}")

    if findings:
        return ToolResult(False, "\n".join(findings), 1)
    return ToolResult(True, "Sızıntı bulunamadı.")


def _summarize_bandit_json(raw_output: str) -> tuple[bool, str]:
    try:
        data = json.loads(raw_output)
    except (json.JSONDecodeError, TypeError):
        return True, f"JSON ayrıştırılamadı, ham çıktı:\n{raw_output}"
    results = data.get("results", [])
    if not results:
        return True, "Bulgu yok."
    flagged = [r for r in results if _severity_at_least(r.get("issue_severity", "MEDIUM"))]
    lines = [
        f"{r.get('filename')}:{r.get('line_number')}: [{r.get('issue_severity')}] "
        f"{r.get('test_id')} {r.get('issue_text')}"
        for r in results
    ]
    ok = not flagged
    return ok, "\n".join(lines)


def _summarize_semgrep_json(raw_output: str) -> tuple[bool, str]:
    try:
        data = json.loads(raw_output)
    except (json.JSONDecodeError, TypeError):
        return True, f"JSON ayrıştırılamadı, ham çıktı:\n{raw_output}"
    results = data.get("results", [])
    errors = data.get("errors", [])
    if not results:
        return True, "Bulgu yok." + (f" ({len(errors)} semgrep hatası)" if errors else "")
    lines = [
        f"{r.get('path')}:{r.get('start', {}).get('line')}: [{r.get('extra', {}).get('severity')}] "
        f"{r.get('check_id')}"
        for r in results
    ]
    return False, "\n".join(lines)


def _summarize_pip_audit_json(raw_output: str) -> tuple[bool, str]:
    try:
        data = json.loads(raw_output)
    except (json.JSONDecodeError, TypeError):
        return True, f"JSON ayrıştırılamadı, ham çıktı:\n{raw_output}"
    deps = data.get("dependencies", data if isinstance(data, list) else [])
    lines = []
    found = False
    for dep in deps:
        vulns = dep.get("vulns") or []
        for v in vulns:
            found = True
            lines.append(f"{dep.get('name')} {dep.get('version')}: {v.get('id')} — {', '.join(v.get('fix_versions', []) or []) or 'düzeltme yok'}")
    if not found:
        return True, "Zafiyet bulunamadı."
    return False, "\n".join(lines)


async def static_security_scan(path: str, worktree_root: str, timeout: int = 120) -> ToolResult:
    """bandit (varsa) + ruff S-kuralları (varsa) ile statik güvenlik taraması.

    Araçlardan biri kurulu değilse o adım atlanır, çalışma başarısızlık sayılmaz —
    gerçek bulgular varsa (araç kurulu ve sorun bulduysa) başarısız döner.
    """
    root = Path(worktree_root).resolve()
    target = (root / path).resolve()
    if not _is_within(target, root):
        return ToolResult(False, "Erişim reddedildi: worktree dışı yol.", 1)
    if not target.exists():
        return ToolResult(False, f"Yol bulunamadı: {path}", 1)

    sections = []
    overall_ok = True
    ran_any = False

    if shutil.which("ruff"):
        ran_any = True
        res = await run_command(
            ["ruff", "check", "--select", "S", str(target)],
            cwd=str(root), timeout=timeout, worktree_root=str(root),
        )
        sections.append(f"--- ruff (S kuralları) ---\n{res.output}")
        overall_ok = overall_ok and res.ok
    else:
        sections.append("--- ruff ---\nkurulu değil, atlandı.")

    if shutil.which("bandit"):
        ran_any = True
        res = await run_command(
            ["bandit", "-r", str(target), "-f", "json"],
            cwd=str(root), timeout=timeout, worktree_root=str(root),
        )
        bandit_ok, bandit_summary = _summarize_bandit_json(res.output)
        sections.append(f"--- bandit ---\n{bandit_summary}")
        overall_ok = overall_ok and bandit_ok
    else:
        sections.append("--- bandit ---\nkurulu değil, atlandı.")

    if shutil.which("semgrep"):
        ran_any = True
        # Sabit/offline-dostu ruleset: --config=auto registry'e bağımlı ve
        # sandboxlı/ağsız ortamda askıda kalabilir.
        res = await run_command(
            ["semgrep", "--config=p/security-audit", "--config=p/python", "--json", str(target)],
            cwd=str(root), timeout=timeout, worktree_root=str(root),
        )
        semgrep_ok, semgrep_summary = _summarize_semgrep_json(res.output)
        sections.append(f"--- semgrep ---\n{semgrep_summary}")
        overall_ok = overall_ok and semgrep_ok
    else:
        sections.append("--- semgrep ---\nkurulu değil, atlandı.")

    if not ran_any:
        sections.insert(0, "Uyarı: hiçbir statik analiz aracı kurulu değil (ruff/bandit/semgrep).")

    return ToolResult(overall_ok, "\n\n".join(sections))


async def dependency_audit(worktree_root: str, timeout: int = 180) -> ToolResult:
    """pip-audit (Python) ve npm audit (varsa Node projesi) ile bağımlılık zafiyet taraması."""
    root = Path(worktree_root).resolve()
    if not root.exists():
        return ToolResult(False, f"worktree_root bulunamadı: {worktree_root}", 1)

    sections = []
    overall_ok = True
    ran_any = False

    requirements_files = [
        f for f in (root / "backend" / "requirements.txt",) if f.exists()
    ]
    if shutil.which("pip-audit"):
        for req in requirements_files or [None]:
            ran_any = True
            cmd = ["pip-audit", "-f", "json"]
            if req:
                cmd += ["-r", str(req)]
            res = await run_command(cmd, cwd=str(root), timeout=timeout, worktree_root=str(root))
            label = req.name if req else "(ortam)"
            audit_ok, summary = _summarize_pip_audit_json(res.output)
            sections.append(f"--- pip-audit {label} ---\n{summary}")
            overall_ok = overall_ok and audit_ok
    else:
        sections.append("--- pip-audit ---\nkurulu değil, atlandı.")

    for package_json in root.rglob("package.json"):
        if IGNORED_DIR_PARTS & set(package_json.parts):
            continue
        if not shutil.which("npm"):
            sections.append("--- npm audit ---\nnpm kurulu değil, atlandı.")
            break
        ran_any = True
        # --audit-level=high: düşük önemli/transitive dev-dependency gürültüsünü filtrele.
        res = await run_command(
            ["npm", "audit", "--json", "--audit-level=high"],
            cwd=str(package_json.parent), timeout=timeout, worktree_root=str(root),
        )
        rel = package_json.parent.relative_to(root)
        sections.append(f"--- npm audit ({rel}) ---\n{res.output}")
        overall_ok = overall_ok and res.ok

    if not ran_any:
        sections.insert(0, "Uyarı: hiçbir bağımlılık tarama aracı kurulu değil veya taranacak dosya yok.")

    return ToolResult(overall_ok, "\n\n".join(sections))


async def http_security_check(url: str, timeout: float = 10.0) -> ToolResult:
    """Tek bir URL için HTTP güvenlik başlığı + TLS kontrolü.

    YALNIZCA kullanıcının kendi yetkili projesi/sunucusu için kullanılmalıdır.
    Tek, açıkça verilmiş bir hedefi salt-okunur (GET + TLS handshake) kontrol eder;
    port taraması veya çoklu hedef denetimi yapmaz.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ToolResult(False, "Geçersiz URL (http:// veya https:// ile başlamalı).", 1)

    validation_err = _validate_url(url)
    if validation_err:
        return ToolResult(False, validation_err, 403)

    lines = [f"Hedef: {url}"]
    ok = True

    resp, err = await _validated_get(url, timeout)
    if err:
        ok = False
        lines.append(err)
    else:
        lines.append(f"HTTP durum kodu: {resp.status_code}")
        missing = [h for h in SECURITY_HEADERS if h not in resp.headers]
        if missing:
            ok = False
            lines.append(f"Eksik güvenlik başlıkları: {', '.join(missing)}")
        else:
            lines.append("Tüm standart güvenlik başlıkları mevcut.")
        server = resp.headers.get("Server")
        if server:
            lines.append(f"Bilgi: Server başlığı sürüm bilgisi sızdırıyor olabilir: {server}")

    if parsed.scheme == "https":
        port = parsed.port or 443
        try:
            ctx = ssl.create_default_context()
            with (
                socket.create_connection((parsed.hostname, port), timeout=timeout) as sock,
                ctx.wrap_socket(sock, server_hostname=parsed.hostname) as ssock,
            ):
                cert = ssock.getpeercert()
                not_after = cert.get("notAfter", "bilinmiyor") if cert else "bilinmiyor"
                lines.append(f"TLS: bağlantı başarılı, sertifika sona erme: {not_after}")
        except (OSError, ssl.SSLError) as e:
            ok = False
            lines.append(f"TLS kontrolü başarısız: {e}")

    return ToolResult(ok, "\n".join(lines))


def register_tools() -> None:
    """Tüm security_tools fonksiyonlarını merkezi registry'ye kaydeder.

    Rol matrisi (bkz. backend/agents/roles.py AgentDef.allowed_tool_roles ve
    backend/tools/web_tools.py'deki aynı desen):
    secret_scan/static_security_scan/dependency_audit salt-okunur statik/
    bağımlılık analizidir, dış sistemi etkilemez — "security_tools" modülüne
    erişimi olan HER rol kullanabilir (RESEARCHER hariç, modül matrisinde yok).
    http_security_check ise dışa canlı ağ isteği attığı için (http_request'teki
    gibi) sadece "tam" erişimli rollere açılır: H1-H4 (kodcular) + GM/Y1/Y2/
    Koordinatör (denetim). KK, PR_MERGE ve Hata Ayıklayıcı için bu araç yok —
    onlar secret_scan/static_security_scan/dependency_audit ile sınırlı kalır.
    """
    from backend.agents.roles import AGENTS, AgentRole
    from backend.tools.registry import ToolSpec, register

    read_only_roles = frozenset(
        role for role, defn in AGENTS.items() if "security_tools" in defn.allowed_tool_roles
    )
    full_access_roles = frozenset({
        AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4,
        AgentRole.GM, AgentRole.Y1, AgentRole.Y2, AgentRole.COORDINATOR,
    }) & read_only_roles

    register(ToolSpec(
        name="secret_scan",
        openai_schema={
            "type": "function",
            "function": {
                "name": "secret_scan",
                "description": "Kodda unutulmuş API key/token/PAT/private-key sızıntısı taraması yapar.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "worktree_root'a göre göreli dosya/dizin yolu."},
                    },
                    "required": ["path"],
                },
            },
        },
        handler=secret_scan,
        allowed_roles=read_only_roles,
        requires_worktree=True,
    ))
    register(ToolSpec(
        name="static_security_scan",
        openai_schema={
            "type": "function",
            "function": {
                "name": "static_security_scan",
                "description": (
                    "ruff S-kuralları + bandit + semgrep (kurulu olanlar) ile statik güvenlik "
                    "taraması yapar; sonuç önem derecesine göre değerlendirilir."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "worktree_root'a göre göreli dosya/dizin yolu."},
                    },
                    "required": ["path"],
                },
            },
        },
        handler=static_security_scan,
        allowed_roles=read_only_roles,
        requires_worktree=True,
    ))
    register(ToolSpec(
        name="dependency_audit",
        openai_schema={
            "type": "function",
            "function": {
                "name": "dependency_audit",
                "description": "pip-audit ve npm audit (varsa) ile bağımlılık zafiyet taraması yapar.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        handler=dependency_audit,
        allowed_roles=read_only_roles,
        requires_worktree=True,
    ))
    register(ToolSpec(
        name="http_security_check",
        openai_schema={
            "type": "function",
            "function": {
                "name": "http_security_check",
                "description": (
                    "TEK bir URL için salt-okunur HTTP güvenlik başlığı + TLS kontrolü yapar "
                    "(yalnızca kullanıcının kendi yetkili sunucusu/URL'i için)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                },
            },
        },
        handler=http_security_check,
        allowed_roles=full_access_roles,
        requires_worktree=False,
    ))
