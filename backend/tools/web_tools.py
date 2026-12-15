"""Web erişim araçları: arama, URL fetch, HTTP istekleri, headless tarayıcı önizleme.

SSRF koruması: `http_request`/`fetch_url`/`browser_preview` hiçbir zaman özel/
loopback/link-local adreslere veya bulut metadata servisine (169.254.169.254)
istek atamaz — RunPod pod'u içinden çalıştığı için bu, dışa açık bir SSRF
vektörü olurdu. Host DNS ile çözülüp IP seviyesinde kontrol edilir (DNS
rebinding'e karşı tam koruma değildir, ama temel SSRF yüzeyini kapatır).
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
from urllib.parse import urlparse

import httpx

from backend.tools.sandbox import ToolResult

DEFAULT_TIMEOUT = 20.0
MAX_BODY_CHARS = 20_000
_ALLOWED_SCHEMES = {"http", "https"}
_ALLOWED_METHODS = {"GET", "POST", "PUT", "DELETE"}
_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal"}
_CLOUD_METADATA_IP = ipaddress.ip_address("169.254.169.254")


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


_MAX_REDIRECTS = 5
_REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}


async def http_request(
    method: str,
    url: str,
    headers: dict | None = None,
    json_body: dict | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> ToolResult:
    """GET/POST/PUT/DELETE HTTP isteği yapar (kendi yazdığın API'leri canlı test etmek için).

    Yönlendirmeler httpx'e bırakılmaz (`follow_redirects=False`): her hop manuel
    olarak takip edilip `_validate_url` ile tekrar doğrulanır. Aksi halde dış bir
    URL, 302 ile bulut metadata (169.254.169.254) veya localhost'a yönlendirerek
    SSRF korumasını hiç doğrulanmadan atlatabilirdi (KK bulgusu).
    """
    method = method.upper()
    if method not in _ALLOWED_METHODS:
        return ToolResult(False, f"Desteklenmeyen metod: {method}", 400)

    current_url = url
    async with httpx.AsyncClient(follow_redirects=False, timeout=timeout) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            err = _validate_url(current_url)
            if err:
                return ToolResult(False, err, 403)
            try:
                resp = await client.request(method, current_url, headers=headers, json=json_body)
            except httpx.HTTPError as e:
                return ToolResult(False, f"İstek hatası: {e}", 1)
            if resp.status_code in _REDIRECT_STATUS_CODES:
                location = resp.headers.get("location")
                if not location:
                    break
                current_url = str(httpx.URL(current_url).join(location))
                continue
            body = resp.text[:MAX_BODY_CHARS]
            ok = resp.status_code < 400
            return ToolResult(ok, f"HTTP {resp.status_code}\n{body}", 0 if ok else resp.status_code)
    return ToolResult(False, "Çok fazla yönlendirme.", 1)


async def fetch_url(url: str, timeout: float = DEFAULT_TIMEOUT) -> ToolResult:
    """Bir URL'nin içeriğini düz metin olarak getirir (HTML etiketleri/script/style temizlenir)."""
    result = await http_request("GET", url, timeout=timeout)
    if not result.ok:
        return result
    body = result.output.split("\n", 1)[1] if "\n" in result.output else result.output
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", body, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return ToolResult(True, text[:MAX_BODY_CHARS])


async def web_search(query: str, max_results: int = 5) -> ToolResult:
    """DuckDuckGo HTML sonuçlarından basit web araması (API anahtarı gerekmez).

    Güncel resmi dokümantasyonu okumak için kullanılır — eski/ezber bilgiye güvenme.
    """
    if not query.strip():
        return ToolResult(False, "Boş sorgu.", 400)
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=DEFAULT_TIMEOUT) as client:
            resp = await client.get(
                "https://duckduckgo.com/html/",
                params={"q": query},
                headers={"User-Agent": "Mozilla/5.0 (compatible; MertSwarmBot/1.0)"},
            )
        resp.raise_for_status()
    except httpx.HTTPError as e:
        return ToolResult(False, f"Arama hatası: {e}", 1)

    raw_results = re.findall(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', resp.text, flags=re.DOTALL
    )
    lines = []
    for href, title in raw_results[: max(1, max_results)]:
        clean_title = re.sub(r"<[^>]+>", "", title).strip()
        lines.append(f"{clean_title}\n{href}")
    if not lines:
        return ToolResult(True, "Sonuç bulunamadı.")
    return ToolResult(True, "\n\n".join(lines))


# Opsiyonel SearXNG fallback — boşsa devre dışı (anahtarsız kalma gereği: kendi
# barındırdığın bir SearXNG instance'ı varsa URL'sini buraya ver).
_SEARXNG_BASE_URL = os.getenv("MERT_SWARM_SEARXNG_URL", "").rstrip("/")
_DEEP_SEARCH_USER_AGENT = "Mozilla/5.0 (compatible; MertSwarmBot/1.0)"


async def _safe_get(url: str, params: dict | None = None, headers: dict | None = None) -> ToolResult:
    """`http_request` üzerinden GET yapar — SSRF korumasını (_validate_url +
    her redirect hop'unda yeniden doğrulama) deep_web_search/fetch_and_extract
    de dahil HER çıkış isteğiyle paylaşır. Kendi httpx client'ını açıp bu
    korumayı atlamaz (Y2/KK gereği)."""
    full_url = str(httpx.URL(url, params=params)) if params else url
    return await http_request("GET", full_url, headers=headers)


def _http_request_body(result: ToolResult) -> str:
    """http_request'in "HTTP <kod>\\n<gövde>" formatından sadece gövdeyi döner."""
    return result.output.split("\n", 1)[1] if "\n" in result.output else result.output


async def _search_duckduckgo(query: str, limit: int) -> list[dict]:
    result = await _safe_get(
        "https://duckduckgo.com/html/",
        params={"q": query},
        headers={"User-Agent": _DEEP_SEARCH_USER_AGENT},
    )
    if not result.ok:
        return []
    body = _http_request_body(result)
    raw_results = re.findall(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', body, flags=re.DOTALL
    )
    items = []
    for href, title in raw_results[:limit]:
        clean_title = re.sub(r"<[^>]+>", "", title).strip()
        if not clean_title:
            continue
        items.append({"source": "duckduckgo", "title": clean_title, "url": href, "snippet": None})
    return items


async def _search_github_repos(query: str, limit: int) -> list[dict]:
    result = await _safe_get(
        "https://api.github.com/search/repositories",
        params={"q": query, "per_page": min(max(limit, 1), 10)},
        headers={"Accept": "application/vnd.github+json", "User-Agent": _DEEP_SEARCH_USER_AGENT},
    )
    if not result.ok:
        return []
    try:
        data = json.loads(_http_request_body(result))
    except (ValueError, TypeError):
        return []
    items = []
    for item in data.get("items", [])[:limit]:
        items.append({
            "source": "github_repo",
            "title": item.get("full_name", ""),
            "url": item.get("html_url", ""),
            "snippet": item.get("description"),
        })
    return items


async def _search_github_code(query: str, limit: int) -> list[dict]:
    """GitHub code search — anahtarsız istekler sıkı rate-limit'e (10/dk) tabi
    ve bazen 401/403 ile reddedilebilir; bu durumda sessizce boş liste döner,
    diğer kaynaklar etkilenmez."""
    result = await _safe_get(
        "https://api.github.com/search/code",
        params={"q": query, "per_page": min(max(limit, 1), 10)},
        headers={"Accept": "application/vnd.github+json", "User-Agent": _DEEP_SEARCH_USER_AGENT},
    )
    if not result.ok:
        return []
    try:
        data = json.loads(_http_request_body(result))
    except (ValueError, TypeError):
        return []
    items = []
    for item in data.get("items", [])[:limit]:
        items.append({
            "source": "github_code",
            "title": item.get("path", ""),
            "url": item.get("html_url", ""),
            "snippet": (item.get("repository") or {}).get("full_name"),
        })
    return items


async def _search_pypi(query: str) -> list[dict]:
    """PyPI'de anahtarsız genel arama API'si yok — sorgu doğrudan bir paket
    adı olabilir varsayımıyla tek paket lookup yapar, bulamazsa boş döner."""
    name = query.strip().split()[0] if query.strip() else ""
    if not name:
        return []
    result = await _safe_get(f"https://pypi.org/pypi/{name}/json")
    if not result.ok:
        return []
    try:
        data = json.loads(_http_request_body(result))
    except (ValueError, TypeError):
        return []
    info = data.get("info", {})
    if not info:
        return []
    return [{
        "source": "pypi",
        "title": f"{info.get('name', name)} {info.get('version', '')}".strip(),
        "url": info.get("project_url") or f"https://pypi.org/project/{name}/",
        "snippet": info.get("summary"),
    }]


async def _search_npm(query: str, limit: int) -> list[dict]:
    result = await _safe_get(
        "https://registry.npmjs.org/-/v1/search",
        params={"text": query, "size": min(max(limit, 1), 10)},
    )
    if not result.ok:
        return []
    try:
        data = json.loads(_http_request_body(result))
    except (ValueError, TypeError):
        return []
    items = []
    for obj in data.get("objects", [])[:limit]:
        pkg = obj.get("package", {})
        items.append({
            "source": "npm",
            "title": f"{pkg.get('name', '')} {pkg.get('version', '')}".strip(),
            "url": pkg.get("links", {}).get("npm") or f"https://www.npmjs.com/package/{pkg.get('name', '')}",
            "snippet": pkg.get("description"),
        })
    return items


async def _search_searxng(query: str, limit: int) -> list[dict]:
    if not _SEARXNG_BASE_URL:
        return []
    result = await _safe_get(
        f"{_SEARXNG_BASE_URL}/search",
        params={"q": query, "format": "json"},
    )
    if not result.ok:
        return []
    try:
        data = json.loads(_http_request_body(result))
    except (ValueError, TypeError):
        return []
    items = []
    for item in data.get("results", [])[:limit]:
        items.append({
            "source": "searxng",
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "snippet": item.get("content"),
        })
    return items


async def deep_web_search(query: str, max_results: int = 10) -> ToolResult:
    """Anahtarsız, çoklu-kaynak derin web araması: DuckDuckGo (genel web) +
    GitHub (repo + code search) + PyPI/npm (paket bilgisi) + opsiyonel SearXNG
    fallback (MERT_SWARM_SEARXNG_URL ayarlıysa). Tüm istekler `http_request`
    üzerinden geçer, dolayısıyla mevcut SSRF/redirect korumasını paylaşır.

    Bir kütüphane sürümü, API parametresi veya eğitim kesme tarihinden sonra
    değişmiş olabilecek herhangi bir teknik gerçek hakkında emin değilsen
    tahmin etme — bunu çağır.
    """
    if not query.strip():
        return ToolResult(False, "Boş sorgu.", 400)
    limit = max(1, min(max_results, 25))
    per_source = max(1, limit // 3 or 1)

    tasks = [
        _search_duckduckgo(query, per_source * 2),
        _search_github_repos(query, per_source),
        _search_github_code(query, per_source),
        _search_pypi(query),
        _search_npm(query, per_source),
        _search_searxng(query, per_source),
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    combined: list[dict] = []
    for r in results:
        if isinstance(r, Exception):
            continue
        combined.extend(r)

    if not combined:
        return ToolResult(True, json.dumps({"query": query, "results": []}, ensure_ascii=False))
    return ToolResult(
        True,
        json.dumps({"query": query, "results": combined[:limit]}, ensure_ascii=False),
    )


async def fetch_and_extract(urls: list[str]) -> ToolResult:
    """Birden fazla URL'yi (en fazla 5) `asyncio.gather` ile paralel çeker ve
    her biri için `fetch_url` ile temiz metin çıkarır (HTML/script/style
    temizlenmiş). `fetch_url` zaten `http_request` üzerinden SSRF korumalı
    geçtiği için burada ek bir httpx client açılmaz — aynı koruma paylaşılır.
    Sonuçlar sadece bellekte tutulur, diske yazılmaz.
    """
    if not urls:
        return ToolResult(False, "En az bir URL gerekli.", 400)
    limited = urls[:5]
    fetched = await asyncio.gather(
        *(fetch_url(u) for u in limited), return_exceptions=True
    )

    pages = []
    all_ok = True
    for u, r in zip(limited, fetched):
        if isinstance(r, Exception):
            pages.append({"url": u, "ok": False, "content": None, "error": str(r)})
            all_ok = False
            continue
        pages.append({
            "url": u,
            "ok": r.ok,
            "content": r.output if r.ok else None,
            "error": None if r.ok else r.output,
        })
        if not r.ok:
            all_ok = False
    return ToolResult(all_ok, json.dumps({"pages": pages}, ensure_ascii=False))


async def browser_preview(
    url: str,
    actions: list[dict] | None = None,
    timeout: float = 30.0,
) -> ToolResult:
    """Headless Chromium ile bir sayfayı render eder: ekran görüntüsü (base64 PNG) +
    konsol/JS hata yakalama + opsiyonel tıklama/form akışı testi.

    actions: [{"type": "click"|"fill"|"wait", "selector": "...", "value": "...", "ms": 500}]
    """
    err = _validate_url(url)
    if err:
        return ToolResult(False, err, 403)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return ToolResult(
            False,
            "playwright kurulu değil (`pip install playwright && playwright install --with-deps --only-shell`).",
            1,
        )

    console_logs: list[str] = []
    page_errors: list[str] = []
    blocked_requests: list[str] = []
    network_log: list[dict] = []

    def _on_response(response) -> None:
        """Y2'nin önerisi: şu ana kadar sadece engellenen istekler (SSRF
        guard) loglanıyordu — başarılı isteklerin durum kodu/süresi de
        teşhis için değerli (ör. 404/500 veren gömülü bir kaynak, yavaş bir
        istek). Timing bilgisi her zaman mevcut olmayabilir (ör. test
        ortamında sahte response), o yüzden eksikse sessizce None bırakılır
        — ağ logu asla sayfa yüklemesini bozmamalı."""
        duration_ms = None
        try:
            timing = response.request.timing
            start, end = timing.get("startTime"), timing.get("responseEnd")
            if start is not None and end is not None and end >= start:
                duration_ms = round(end - start, 1)
        except Exception:  # noqa: BLE001
            duration_ms = None
        network_log.append({
            "url": response.url,
            "status": response.status,
            "duration_ms": duration_ms,
        })

    async def _guard_navigation(route):
        """Her ağ isteğini (ana navigasyon + yönlendirmeler + alt kaynaklar)
        _validate_url ile doğrular. Sadece ilk `url` kontrolü yeterli değil:
        sayfa içi yönlendirme veya gömülü bir kaynak (ör. <img>) SSRF korumasını
        atlatıp bulut metadata/iç ağa istek attırabilir, hatta sonucu ekran
        görüntüsü/konsol çıktısı üzerinden sızdırabilir (KK bulgusu)."""
        target = route.request.url
        err = _validate_url(target)
        if err:
            blocked_requests.append(f"{target}: {err}")
            await route.abort()
        else:
            await route.continue_()

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route("**/*", _guard_navigation)
                page.on("console", lambda msg: console_logs.append(f"[{msg.type}] {msg.text}"))
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))
                page.on("response", _on_response)
                try:
                    await page.goto(url, timeout=timeout * 1000)
                except Exception:
                    if blocked_requests:
                        # Ana navigasyon/yönlendirme SSRF korumasına takıldı — tarayıcı
                        # hatası değil, beklenen blokaj. Ekran görüntüsü alınmaz.
                        return ToolResult(
                            False,
                            f"Erişim reddedildi (SSRF koruması): {blocked_requests[0]}",
                            403,
                        )
                    raise
                for action in actions or []:
                    kind = action.get("type")
                    selector = action.get("selector")
                    if kind == "click" and selector:
                        await page.click(selector, timeout=5000)
                    elif kind == "fill" and selector:
                        await page.fill(selector, action.get("value", ""), timeout=5000)
                    elif kind == "wait":
                        await page.wait_for_timeout(action.get("ms", 500))
                screenshot_bytes = await page.screenshot(full_page=True)
            finally:
                await browser.close()
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, f"Tarayıcı hatası: {e}", 1)

    import base64

    report = {
        "screenshot_base64": base64.b64encode(screenshot_bytes).decode("ascii"),
        "console": console_logs,
        "errors": page_errors,
        "blocked_requests": blocked_requests,
        "network_log": network_log,
    }
    ok = not page_errors and not blocked_requests
    return ToolResult(ok, json.dumps(report, ensure_ascii=False))


def register_tools() -> None:
    """Tüm web_tools fonksiyonlarını merkezi registry'ye kaydeder.

    Rol matrisi (Yönetici 2 notu): web_search/fetch_url salt-okunur olduğu
    için web_tools modülüne erişimi olan HER rol kullanabilir. http_request
    (POST/PUT/DELETE ile dış sistemleri etkileyebilir) ve browser_preview
    (tıklama/form gönderimi) ise sadece "tam" erişimli rollere açılır:
    H1-H4 (kodcular) + GM/Y1/Y2/Koordinatör (denetim). KK, PR&Merge,
    Hata Ayıklayıcı ve Araştırmacı için tabloda bu ikisi "okuma" ya da
    hiç yok — onlar web_search/fetch_url ile sınırlı kalır.
    """
    from backend.agents.roles import AGENTS, AgentRole
    from backend.tools.registry import ToolSpec, register

    read_only_roles = frozenset(
        role for role, defn in AGENTS.items() if "web_tools" in defn.allowed_tool_roles
    )
    full_access_roles = frozenset({
        AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4,
        AgentRole.GM, AgentRole.Y1, AgentRole.Y2, AgentRole.COORDINATOR,
    }) & read_only_roles

    register(ToolSpec(
        name="web_search",
        openai_schema={
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "İnternette arama yapar, en alakalı sonuçların başlık+URL listesini döndürür.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Arama sorgusu."},
                        "max_results": {"type": "integer", "description": "Maksimum sonuç sayısı.", "default": 5},
                    },
                    "required": ["query"],
                },
            },
        },
        handler=web_search,
        allowed_roles=read_only_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="fetch_url",
        openai_schema={
            "type": "function",
            "function": {
                "name": "fetch_url",
                "description": "Bir URL'nin içeriğini düz metin olarak getirir (HTML temizlenmiş).",
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                },
            },
        },
        handler=fetch_url,
        allowed_roles=read_only_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="deep_web_search",
        openai_schema={
            "type": "function",
            "function": {
                "name": "deep_web_search",
                "description": (
                    "Search the web across multiple keyless sources (DuckDuckGo, GitHub "
                    "code/repos, PyPI/npm registries, optional SearXNG) for current, "
                    "authoritative info. Use whenever unsure about a library version, "
                    "API parameter, or error message — never guess."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "default": 10},
                    },
                    "required": ["query"],
                },
            },
        },
        handler=deep_web_search,
        allowed_roles=read_only_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="fetch_and_extract",
        openai_schema={
            "type": "function",
            "function": {
                "name": "fetch_and_extract",
                "description": (
                    "Fetch 1-5 URLs in parallel and extract clean text + code blocks "
                    "(e.g. official docs). Only pass URLs from deep_web_search or "
                    "already-known-safe; SSRF protections apply automatically."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "urls": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 5,
                        },
                    },
                    "required": ["urls"],
                },
            },
        },
        handler=fetch_and_extract,
        allowed_roles=read_only_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="http_request",
        openai_schema={
            "type": "function",
            "function": {
                "name": "http_request",
                "description": "GET/POST/PUT/DELETE HTTP isteği yapar (kendi API'lerini canlı test etmek için).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "method": {"type": "string", "enum": sorted(_ALLOWED_METHODS)},
                        "url": {"type": "string"},
                        "headers": {"type": "object"},
                        "json_body": {"type": "object"},
                    },
                    "required": ["method", "url"],
                },
            },
        },
        handler=http_request,
        allowed_roles=full_access_roles,
        requires_worktree=False,
    ))
    register(ToolSpec(
        name="browser_preview",
        openai_schema={
            "type": "function",
            "function": {
                "name": "browser_preview",
                "description": (
                    "Headless Chromium ile bir sayfayı render edip ekran görüntüsü alır, "
                    "konsol/JS hatalarını yakalar ve opsiyonel tıklama/form akışını test eder."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "actions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "type": {"type": "string", "enum": ["click", "fill", "wait"]},
                                    "selector": {"type": "string"},
                                    "value": {"type": "string"},
                                    "ms": {"type": "integer"},
                                },
                            },
                        },
                    },
                    "required": ["url"],
                },
            },
        },
        handler=browser_preview,
        allowed_roles=full_access_roles,
        requires_worktree=False,
    ))
