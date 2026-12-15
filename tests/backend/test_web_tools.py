"""backend/tools/web_tools.py — SSRF koruması, HTTP/arama/fetch ve registry entegrasyonu testleri."""
import builtins
import socket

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


# ── Registry entegrasyonu ───────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _clean_registry():
    registry.unregister_all()
    yield
    registry.unregister_all()


def test_register_tools_adds_all_four():
    web_tools.register_tools()
    assert {"web_search", "fetch_url", "http_request", "browser_preview"} <= set(registry.TOOL_REGISTRY)


def test_register_tools_read_only_available_to_every_role():
    web_tools.register_tools()
    for role in AgentRole:
        names = {s["function"]["name"] for s in registry.tools_for_role(role)}
        assert "web_search" in names
        assert "fetch_url" in names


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
