"""backend/tools/web_tools.py — SSRF koruması, HTTP/arama/fetch ve registry entegrasyonu testleri."""
import base64
import builtins
import http.server
import json
import socket
import sys
import threading
import types
from contextlib import contextmanager

import httpx
import pytest

from backend.agents.roles import AgentRole
from backend.tools import registry, web_tools

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _fake_async_client(handler):
    """httpx.AsyncClient'ı MockTransport ile değiştirir — gerçek ağ çağrısı yapılmaz.

    `_REAL_ASYNC_CLIENT`'ı kullanır (patch edilmiş `web_tools.httpx.AsyncClient`'ı
    değil) — aksi halde kendi kendini çağırıp sonsuz özyinelemeye girer.
    """
    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    return factory


_SAFE_PUBLIC_IP = "93.184.216.34"


@pytest.fixture(autouse=True)
def _fake_dns(monkeypatch):
    """Gerçek DNS çözümlemesi yapılmasın: bilinen test domain'leri güvenli genel
    bir IP'ye, `*.invalid` ise çözümlenemez bir host'a eşlenir. IP-literal SSRF
    kontrolleri zaten DNS'e hiç gitmeden, ipaddress modülüyle yapılır."""
    def fake_getaddrinfo(host, *args, **kwargs):
        if host.endswith(".invalid"):
            raise socket.gaierror(f"çözümlenemedi: {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (_SAFE_PUBLIC_IP, 0))]

    monkeypatch.setattr(web_tools.socket, "getaddrinfo", fake_getaddrinfo)


# ── SSRF / URL doğrulama ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_http_request_blocks_loopback():
    result = await web_tools.http_request("GET", "http://127.0.0.1:8000/secret")
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_http_request_blocks_localhost_hostname():
    result = await web_tools.http_request("GET", "http://localhost/admin")
    assert not result.ok


@pytest.mark.asyncio
async def test_http_request_blocks_cloud_metadata_ip():
    result = await web_tools.http_request("GET", "http://169.254.169.254/latest/meta-data/")
    assert not result.ok


@pytest.mark.asyncio
async def test_http_request_blocks_private_range():
    result = await web_tools.http_request("GET", "http://10.0.0.5/internal")
    assert not result.ok


@pytest.mark.asyncio
async def test_http_request_blocks_non_http_scheme():
    result = await web_tools.http_request("GET", "file:///etc/passwd")
    assert not result.ok


@pytest.mark.asyncio
async def test_http_request_unsupported_method():
    result = await web_tools.http_request("PATCH", "https://example.com")
    assert not result.ok
    assert result.exit_code == 400


@pytest.mark.asyncio
async def test_http_request_blocks_unresolvable_host():
    result = await web_tools.http_request("GET", "http://this-host-does-not-exist.invalid/")
    assert not result.ok


# ── Başarılı istekler (httpx.MockTransport ile ağ çağrısı yok) ──────────────

@pytest.mark.asyncio
async def test_http_request_success(monkeypatch):
    def handler(request):
        return httpx.Response(200, text="merhaba")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.http_request("GET", "https://example.com")
    assert result.ok
    assert "merhaba" in result.output


@pytest.mark.asyncio
async def test_http_request_follows_safe_redirect(monkeypatch):
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/landed"})
        return httpx.Response(200, text="hedefe ulaşıldı")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.http_request("GET", "https://example.com/start")
    assert result.ok
    assert "hedefe ulaşıldı" in result.output


@pytest.mark.asyncio
async def test_http_request_rejects_redirect_to_cloud_metadata(monkeypatch):
    """KK/Yönetici 2 bulgusu: follow_redirects=True ile dış bir URL, 302 ile
    169.254.169.254'e yönlendirerek SSRF korumasını atlatabiliyordu. Artık her
    hop tekrar doğrulanıyor — ikinci hop'a asla istek atılmamalı."""
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.http_request("GET", "https://example.com/start")
    assert not result.ok
    assert result.exit_code == 403
    assert len(calls) == 1  # metadata IP'ye asla gerçek istek atılmadı


@pytest.mark.asyncio
async def test_http_request_rejects_redirect_to_localhost(monkeypatch):
    def handler(request):
        return httpx.Response(302, headers={"location": "http://localhost/admin"})

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.http_request("GET", "https://example.com/start")
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_http_request_too_many_redirects(monkeypatch):
    def handler(request):
        return httpx.Response(302, headers={"location": "/next"})

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.http_request("GET", "https://example.com/start")
    assert not result.ok


@pytest.mark.asyncio
async def test_http_request_4xx_marks_not_ok(monkeypatch):
    def handler(request):
        return httpx.Response(404, text="yok")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.http_request("GET", "https://example.com/missing")
    assert not result.ok
    assert result.exit_code == 404


@pytest.mark.asyncio
async def test_fetch_url_strips_html_and_scripts(monkeypatch):
    html = "<html><body><h1>Başlık</h1><script>evil()</script></body></html>"

    def handler(request):
        return httpx.Response(200, text=html)

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.fetch_url("https://example.com")
    assert result.ok
    assert "Başlık" in result.output
    assert "evil" not in result.output


@pytest.mark.asyncio
async def test_web_search_parses_results(monkeypatch):
    html = '<a class="result__a" href="https://example.com/x">Örnek <b>Sonuç</b></a>'

    def handler(request):
        return httpx.Response(200, text=html)

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.web_search("örnek sorgu")
    assert result.ok
    assert "https://example.com/x" in result.output
    assert "Örnek Sonuç" in result.output


@pytest.mark.asyncio
async def test_web_search_empty_query():
    result = await web_tools.web_search("   ")
    assert not result.ok


@pytest.mark.asyncio
async def test_web_search_no_results(monkeypatch):
    def handler(request):
        return httpx.Response(200, text="<html></html>")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.web_search("hiçbirşeybulunamasın")
    assert result.ok
    assert "bulunamadı" in result.output


# ── deep_web_search ──────────────────────────────────────────────────────

def _deep_search_handler(request):
    host = request.url.host
    if host == "duckduckgo.com":
        return httpx.Response(
            200,
            text='<a class="result__a" href="https://example.com/ddg">DDG <b>Sonuç</b></a>',
        )
    if host == "api.github.com" and "/search/repositories" in str(request.url):
        return httpx.Response(200, json={"items": [
            {"full_name": "org/repo", "html_url": "https://github.com/org/repo", "description": "desc"},
        ]})
    if host == "api.github.com" and "/search/code" in str(request.url):
        return httpx.Response(200, json={"items": [
            {"path": "src/x.py", "html_url": "https://github.com/org/repo/blob/main/src/x.py",
             "repository": {"full_name": "org/repo"}},
        ]})
    if host == "pypi.org":
        return httpx.Response(200, json={"info": {
            "name": "requests", "version": "2.32.0",
            "project_url": "https://pypi.org/project/requests/", "summary": "HTTP for humans",
        }})
    if host == "registry.npmjs.org":
        return httpx.Response(200, json={"objects": [
            {"package": {"name": "axios", "version": "1.7.0", "description": "promise based http client",
                         "links": {"npm": "https://www.npmjs.com/package/axios"}}},
        ]})
    return httpx.Response(404, text="bilinmeyen host")


@pytest.mark.asyncio
async def test_deep_web_search_combines_all_keyless_sources(monkeypatch):
    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(_deep_search_handler))
    result = await web_tools.deep_web_search("requests", max_results=10)
    assert result.ok
    data = __import__("json").loads(result.output)
    sources = {item["source"] for item in data["results"]}
    assert sources == {"duckduckgo", "github_repo", "github_code", "pypi", "npm"}


@pytest.mark.asyncio
async def test_deep_web_search_empty_query():
    result = await web_tools.deep_web_search("   ")
    assert not result.ok


@pytest.mark.asyncio
async def test_deep_web_search_one_failing_source_does_not_break_others(monkeypatch):
    """GitHub code search anahtarsız isteklerde 403/401 ile reddedebilir —
    bir kaynağın hata vermesi diğerlerini etkilememeli."""
    def handler(request):
        if request.url.host == "api.github.com" and "/search/code" in str(request.url):
            return httpx.Response(403, text="rate limited")
        return _deep_search_handler(request)

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.deep_web_search("requests", max_results=10)
    assert result.ok
    data = __import__("json").loads(result.output)
    sources = {item["source"] for item in data["results"]}
    assert "github_code" not in sources
    assert "duckduckgo" in sources and "pypi" in sources


@pytest.mark.asyncio
async def test_deep_web_search_respects_max_results_cap(monkeypatch):
    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(_deep_search_handler))
    result = await web_tools.deep_web_search("requests", max_results=2)
    data = __import__("json").loads(result.output)
    assert len(data["results"]) <= 2


@pytest.mark.asyncio
async def test_deep_web_search_searxng_disabled_by_default(monkeypatch):
    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(_deep_search_handler))
    result = await web_tools.deep_web_search("requests", max_results=10)
    data = __import__("json").loads(result.output)
    assert all(item["source"] != "searxng" for item in data["results"])


@pytest.mark.asyncio
async def test_deep_web_search_uses_searxng_when_configured(monkeypatch):
    monkeypatch.setattr(web_tools, "_SEARXNG_BASE_URL", "https://searx.example.com")

    def handler(request):
        if request.url.host == "searx.example.com":
            return httpx.Response(200, json={"results": [
                {"title": "SearXNG Sonucu", "url": "https://example.com/sx", "content": "özet"},
            ]})
        return _deep_search_handler(request)

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.deep_web_search("requests", max_results=10)
    data = __import__("json").loads(result.output)
    sources = {item["source"] for item in data["results"]}
    assert "searxng" in sources


# ── fetch_and_extract ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fetch_and_extract_fetches_multiple_urls_in_parallel(monkeypatch):
    def handler(request):
        if "a.example.com" in str(request.url):
            return httpx.Response(200, text="<h1>Sayfa A</h1>")
        return httpx.Response(200, text="<h1>Sayfa B</h1>")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.fetch_and_extract(
        ["https://a.example.com", "https://b.example.com"]
    )
    assert result.ok
    data = __import__("json").loads(result.output)
    assert len(data["pages"]) == 2
    assert "Sayfa A" in data["pages"][0]["content"]
    assert "Sayfa B" in data["pages"][1]["content"]


@pytest.mark.asyncio
async def test_fetch_and_extract_caps_at_five_urls(monkeypatch):
    def handler(request):
        return httpx.Response(200, text="<p>ok</p>")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    urls = [f"https://example.com/{i}" for i in range(8)]
    result = await web_tools.fetch_and_extract(urls)
    data = __import__("json").loads(result.output)
    assert len(data["pages"]) == 5


@pytest.mark.asyncio
async def test_fetch_and_extract_empty_urls():
    result = await web_tools.fetch_and_extract([])
    assert not result.ok


@pytest.mark.asyncio
async def test_fetch_and_extract_reports_per_url_failure_without_failing_others(monkeypatch):
    def handler(request):
        if "blocked" in str(request.url):
            return httpx.Response(500, text="hata")
        return httpx.Response(200, text="<p>ok</p>")

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", _fake_async_client(handler))
    result = await web_tools.fetch_and_extract(
        ["https://example.com/ok", "https://example.com/blocked"]
    )
    assert not result.ok  # en az bir sayfa başarısız
    data = __import__("json").loads(result.output)
    assert data["pages"][0]["ok"] is True
    assert data["pages"][1]["ok"] is False


# ── browser_preview ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_browser_preview_rejects_private_url():
    result = await web_tools.browser_preview("http://localhost/admin")
    assert not result.ok
    assert result.exit_code == 403


@pytest.mark.asyncio
async def test_browser_preview_missing_playwright(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "playwright.async_api":
            raise ImportError("no playwright")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    result = await web_tools.browser_preview("https://example.com")
    assert not result.ok
    assert "playwright" in result.output.lower()


class _FakeRoute:
    def __init__(self, url: str):
        self.request = types.SimpleNamespace(url=url)
        self.aborted = False
        self.continued = False

    async def abort(self):
        self.aborted = True

    async def continue_(self):
        self.continued = True


class _FakeResponse:
    def __init__(self, url: str, status: int, timing: dict | None):
        self.url = url
        self.status = status
        self.request = types.SimpleNamespace(timing=timing)


def _install_fake_playwright(
    monkeypatch, *, redirect_target: str, screenshot_calls: list,
    response_status: int = 200, response_timing: dict | None = None,
):
    """Gerçek Chromium başlatmadan `browser_preview`'ün route-guard mantığını
    test eder: page.goto() sırasında sayfanın `redirect_target`'a gittiğini
    simüle edip kayıtlı guard handler'ını tetikler."""
    captured = {}

    class FakePage:
        def __init__(self):
            self._console_cb = None
            self._error_cb = None
            self._response_cb = None

        async def route(self, pattern, handler):
            captured["handler"] = handler

        def on(self, event, cb):
            if event == "console":
                self._console_cb = cb
            elif event == "pageerror":
                self._error_cb = cb
            elif event == "response":
                self._response_cb = cb

        async def goto(self, url, timeout=None):
            fake_route = _FakeRoute(redirect_target)
            await captured["handler"](fake_route)
            if fake_route.aborted:
                raise RuntimeError("net::ERR_FAILED (guard aborted)")
            if self._response_cb:
                self._response_cb(_FakeResponse(redirect_target, response_status, response_timing))

        async def click(self, *a, **k):
            pass

        async def fill(self, *a, **k):
            pass

        async def wait_for_timeout(self, *a, **k):
            pass

        async def screenshot(self, **k):
            screenshot_calls.append(True)
            return b"\x89PNG"

    class FakeBrowser:
        async def new_page(self):
            return FakePage()

        async def close(self):
            pass

    class FakeChromium:
        async def launch(self, headless=True):
            return FakeBrowser()

    class FakePlaywrightContext:
        chromium = FakeChromium()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    fake_module = types.SimpleNamespace(async_playwright=lambda: FakePlaywrightContext())
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_module)


@pytest.mark.asyncio
async def test_browser_preview_blocks_ssrf_via_route_guard(monkeypatch):
    """KK bulgusu: ilk URL doğrulaması yeterli değil — sayfa içi yönlendirme veya
    gömülü bir kaynak bulut metadata/iç ağa istek attırabilir. `page.route` ile
    kayıtlı guard, böyle bir isteği abort etmeli ve ekran görüntüsü alınmamalı."""
    screenshot_calls: list = []
    _install_fake_playwright(
        monkeypatch, redirect_target="http://169.254.169.254/latest/meta-data/", screenshot_calls=screenshot_calls
    )
    result = await web_tools.browser_preview("https://example.com")
    assert not result.ok
    assert result.exit_code == 403
    assert "SSRF" in result.output
    assert screenshot_calls == []  # ekran görüntüsü hiç alınmadı


@pytest.mark.asyncio
async def test_browser_preview_allows_safe_navigation(monkeypatch):
    screenshot_calls: list = []
    _install_fake_playwright(monkeypatch, redirect_target="https://example.com/", screenshot_calls=screenshot_calls)
    result = await web_tools.browser_preview("https://example.com")
    assert result.ok
    assert screenshot_calls == [True]


@pytest.mark.asyncio
async def test_browser_preview_logs_successful_requests_with_status_and_timing(monkeypatch):
    """Y2'nin önerisi: önceden sadece engellenen istekler loglanıyordu —
    başarılı isteklerin durum kodu/süresi de network_log'da görünmeli."""
    screenshot_calls: list = []
    _install_fake_playwright(
        monkeypatch, redirect_target="https://example.com/", screenshot_calls=screenshot_calls,
        response_status=200, response_timing={"startTime": 10.0, "responseEnd": 42.5},
    )
    result = await web_tools.browser_preview("https://example.com")
    report = json.loads(result.output)
    assert report["network_log"] == [
        {"url": "https://example.com/", "status": 200, "duration_ms": 32.5}
    ]


@pytest.mark.asyncio
async def test_browser_preview_network_log_tolerates_missing_timing(monkeypatch):
    """Playwright'ta timing her zaman mevcut olmayabilir (ör. engellenmiş bir
    kaynak) — eksikse ağ logu çökmemeli, sadece duration_ms None kalmalı."""
    screenshot_calls: list = []
    _install_fake_playwright(
        monkeypatch, redirect_target="https://example.com/", screenshot_calls=screenshot_calls,
        response_status=404, response_timing=None,
    )
    result = await web_tools.browser_preview("https://example.com")
    report = json.loads(result.output)
    assert report["network_log"] == [
        {"url": "https://example.com/", "status": 404, "duration_ms": None}
    ]


# ── Gerçek Chromium entegrasyon testi (mock YOK) ────────────────────────────
#
# Yukarıdaki testlerin hepsi `playwright.async_api`'yi tamamen mock'luyor —
# bu, `browser_preview`'ün Playwright API'sini doğru çağırdığını kanıtlar ama
# gerçek bir Chromium'un fiilen açılıp sayfayı render ettiğini, konsol
# loglarını yakaladığını ve geçerli bir PNG ürettiğini KANITLAMAZ (CLAUDE.md
# CLAIM≠PROOF kuralına göre bu bir açıktı — Y1'in "odak kilidi" bulgusu).
#
# SSRF korumasının kendi testleri yukarıda zaten var; bu test SADECE
# Playwright entegrasyonunun gerçek bir tarayıcıyla çalıştığını doğruluyor,
# bu yüzden `_validate_url`'u bu testte bilinçli olarak devre dışı bırakıp
# yerel bir HTTP sunucusuna (127.0.0.1) gidiyor. CI'da gerçek Chromium
# kurulu değilse (`playwright install --with-deps chromium` adımı eksikse)
# test sessizce geçmez — net bir mesajla `skip` edilir.

@contextmanager
def _local_http_page(html: bytes):
    """Verilen HTML'i localhost'ta rastgele bir portta sunan gerçek bir HTTP
    sunucusu başlatır (bağlam yöneticisinden çıkınca kapanır)."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, *_args):
            pass  # test çıktısını kirletmesin

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.mark.asyncio
async def test_browser_preview_real_chromium_renders_page_and_captures_console(monkeypatch):
    """Gerçek (mock'suz) Chromium ile uçtan uca: yerel bir sayfayı açar,
    console.log'u yakalar ve geçerli bir PNG ekran görüntüsü üretir."""
    page_html = b"""<!DOCTYPE html><html><body>
    <script>console.log('mert_swarm_canli_test_123');</script>
    <h1>canli test</h1>
    </body></html>"""

    # SSRF koruması zaten ayrı testlerle kanıtlanmış (bkz. yukarı) — burada
    # SADECE Playwright/Chromium entegrasyonunu test etmek için yerel sunucuya
    # izin veriyoruz.
    monkeypatch.setattr(web_tools, "_validate_url", lambda url: None)

    with _local_http_page(page_html) as port:
        try:
            result = await web_tools.browser_preview(f"http://127.0.0.1:{port}/")
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Gerçek Chromium bu ortamda çalıştırılamadı: {e}")

    if not result.ok and "Executable doesn't exist" in result.output:
        pytest.skip(
            "Chromium kurulu değil — CI'da `playwright install --with-deps "
            f"chromium` adımı eksik olabilir: {result.output}"
        )

    assert result.ok, result.output
    data = json.loads(result.output)
    png_bytes = base64.b64decode(data["screenshot_base64"])
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"  # gerçek bir PNG imzası
    assert any("mert_swarm_canli_test_123" in line for line in data["console"])
    assert data["errors"] == []
    assert data["blocked_requests"] == []


# ── Registry entegrasyonu ───────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _clean_registry():
    registry.unregister_all()
    yield
    registry.unregister_all()


def test_register_tools_adds_all_six():
    web_tools.register_tools()
    assert {
        "web_search", "fetch_url", "deep_web_search", "fetch_and_extract",
        "http_request", "browser_preview",
    } <= set(registry.TOOL_REGISTRY)


def test_register_tools_read_only_available_to_every_role():
    web_tools.register_tools()
    for role in AgentRole:
        names = {s["function"]["name"] for s in registry.tools_for_role(role)}
        assert "web_search" in names
        assert "fetch_url" in names
        assert "deep_web_search" in names
        assert "fetch_and_extract" in names


def test_register_tools_restricts_http_request_and_browser_preview():
    web_tools.register_tools()
    kk_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.KK)}
    researcher_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.RESEARCHER)}
    h2_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.H2)}

    assert "http_request" not in kk_names
    assert "browser_preview" not in kk_names
    assert "http_request" not in researcher_names
    assert "browser_preview" not in researcher_names
    assert "http_request" in h2_names
    assert "browser_preview" in h2_names


@pytest.mark.asyncio
async def test_dispatch_tool_call_denies_researcher_http_request():
    web_tools.register_tools()
    result = await registry.dispatch_tool_call(AgentRole.RESEARCHER, "http_request", {
        "method": "GET", "url": "https://example.com",
    })
    assert not result.ok
    assert result.exit_code == 403
