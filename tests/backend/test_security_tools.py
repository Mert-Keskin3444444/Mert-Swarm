"""security_tools.py unit testleri."""
from pathlib import Path
from typing import ClassVar

import httpx
import pytest

from backend.tools import security_tools
from backend.tools.security_tools import (
    dependency_audit,
    http_security_check,
    secret_scan,
    static_security_scan,
)


@pytest.fixture
def tmp_worktree(tmp_path: Path) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "clean.py").write_text("print('merhaba')\n")
    return str(tmp_path)


# --- secret_scan --------------------------------------------------------


@pytest.mark.asyncio
async def test_secret_scan_clean(tmp_worktree):
    result = await secret_scan(".", tmp_worktree)
    assert result.ok
    assert "bulunamadı" in result.output


@pytest.mark.asyncio
async def test_secret_scan_detects_aws_key(tmp_worktree):
    Path(tmp_worktree, "src", "config.py").write_text(
        'AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n'
    )
    result = await secret_scan(".", tmp_worktree)
    assert not result.ok
    assert "AWS Access Key" in result.output
    assert "config.py" in result.output


@pytest.mark.asyncio
async def test_secret_scan_detects_generic_secret_assignment(tmp_worktree):
    Path(tmp_worktree, "src", "settings.py").write_text(
        'api_key = "sk-abcdefghijklmnopqrstuvwx"\n'
    )
    result = await secret_scan(".", tmp_worktree)
    assert not result.ok
    assert "Generic API Key/Secret Assignment" in result.output


@pytest.mark.asyncio
async def test_secret_scan_detects_private_key_block(tmp_worktree):
    Path(tmp_worktree, "id_rsa").write_text("-----BEGIN RSA PRIVATE KEY-----\nMIIB...\n")
    result = await secret_scan(".", tmp_worktree)
    assert not result.ok
    assert "Private Key Block" in result.output


@pytest.mark.asyncio
async def test_secret_scan_ignores_node_modules(tmp_worktree):
    nm = Path(tmp_worktree, "node_modules", "pkg")
    nm.mkdir(parents=True)
    (nm / "index.js").write_text('const token = "AKIAABCDEFGHIJKLMNOP";\n')
    result = await secret_scan(".", tmp_worktree)
    assert result.ok


@pytest.mark.asyncio
async def test_secret_scan_single_file(tmp_worktree):
    f = Path(tmp_worktree, "leak.env")
    f.write_text('SECRET="xxxxxxxxxxxxxxxxxxxx"\n')
    result = await secret_scan("leak.env", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_secret_scan_path_traversal(tmp_worktree):
    result = await secret_scan("../../etc", tmp_worktree)
    assert not result.ok
    assert "reddedildi" in result.output


@pytest.mark.asyncio
async def test_secret_scan_sibling_dir_prefix_bypass(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sibling = tmp_path / "work-evil"
    sibling.mkdir()
    (sibling / "secret.py").write_text('token = "AKIAABCDEFGHIJKLMNOP"\n')
    result = await secret_scan(f"../{sibling.name}", str(root))
    assert not result.ok
    assert "reddedildi" in result.output


@pytest.mark.asyncio
async def test_secret_scan_not_found(tmp_worktree):
    result = await secret_scan("nope", tmp_worktree)
    assert not result.ok
    assert "bulunamadı" in result.output


# --- static_security_scan -----------------------------------------------


@pytest.mark.asyncio
async def test_static_security_scan_path_traversal(tmp_worktree):
    result = await static_security_scan("../../etc", tmp_worktree)
    assert not result.ok
    assert "reddedildi" in result.output


@pytest.mark.asyncio
async def test_static_security_scan_not_found(tmp_worktree):
    result = await static_security_scan("nope", tmp_worktree)
    assert not result.ok


@pytest.mark.asyncio
async def test_static_security_scan_no_tools_installed(tmp_worktree, monkeypatch):
    monkeypatch.setattr(security_tools.shutil, "which", lambda _name: None)
    result = await static_security_scan(".", tmp_worktree)
    assert result.ok  # hiçbiri kurulu değilse başarısızlık sayılmaz
    assert "kurulu değil" in result.output
    assert "hiçbir statik analiz aracı kurulu değil" in result.output


@pytest.mark.asyncio
async def test_static_security_scan_bandit_finds_issue(tmp_worktree, monkeypatch):
    monkeypatch.setattr(
        security_tools.shutil, "which",
        lambda name: "/usr/bin/bandit" if name == "bandit" else None,
    )

    bandit_json = (
        '{"results": [{"filename": "src/clean.py", "line_number": 1, '
        '"issue_severity": "HIGH", "test_id": "B105", '
        '"issue_text": "hardcoded password bulundu"}]}'
    )

    async def fake_run_command(cmd, cwd, timeout, worktree_root):
        return security_tools.ToolResult(True, bandit_json, 1)

    monkeypatch.setattr(security_tools, "run_command", fake_run_command)
    result = await static_security_scan(".", tmp_worktree)
    assert not result.ok
    assert "hardcoded password" in result.output


@pytest.mark.asyncio
async def test_static_security_scan_bandit_low_severity_passes(tmp_worktree, monkeypatch):
    monkeypatch.setattr(
        security_tools.shutil, "which",
        lambda name: "/usr/bin/bandit" if name == "bandit" else None,
    )

    bandit_json = (
        '{"results": [{"filename": "src/clean.py", "line_number": 1, '
        '"issue_severity": "LOW", "test_id": "B101", "issue_text": "assert kullanımı"}]}'
    )

    async def fake_run_command(cmd, cwd, timeout, worktree_root):
        return security_tools.ToolResult(True, bandit_json, 1)

    monkeypatch.setattr(security_tools, "run_command", fake_run_command)
    result = await static_security_scan(".", tmp_worktree)
    assert result.ok


# --- dependency_audit -----------------------------------------------------


@pytest.mark.asyncio
async def test_dependency_audit_no_tools_installed(tmp_worktree, monkeypatch):
    monkeypatch.setattr(security_tools.shutil, "which", lambda _name: None)
    result = await dependency_audit(tmp_worktree)
    assert result.ok
    assert "pip-audit" in result.output


@pytest.mark.asyncio
async def test_dependency_audit_missing_worktree(tmp_path):
    result = await dependency_audit(str(tmp_path / "does-not-exist"))
    assert not result.ok


@pytest.mark.asyncio
async def test_dependency_audit_pip_audit_finds_vuln(tmp_path, monkeypatch):
    backend_dir = tmp_path / "backend"
    backend_dir.mkdir()
    (backend_dir / "requirements.txt").write_text("requests==2.0.0\n")
    monkeypatch.setattr(
        security_tools.shutil, "which",
        lambda name: "/usr/bin/pip-audit" if name == "pip-audit" else None,
    )

    pip_audit_json = (
        '{"dependencies": [{"name": "requests", "version": "2.0.0", '
        '"vulns": [{"id": "PYSEC-0000-0000", "fix_versions": ["2.31.0"]}]}]}'
    )

    async def fake_run_command(cmd, cwd, timeout, worktree_root):
        return security_tools.ToolResult(False, pip_audit_json, 1)

    monkeypatch.setattr(security_tools, "run_command", fake_run_command)
    result = await dependency_audit(str(tmp_path))
    assert not result.ok
    assert "PYSEC-0000-0000" in result.output


@pytest.mark.asyncio
async def test_dependency_audit_npm_runs_for_package_json(tmp_path, monkeypatch):
    (tmp_path / "desktop").mkdir()
    (tmp_path / "desktop" / "package.json").write_text("{}")
    monkeypatch.setattr(
        security_tools.shutil, "which",
        lambda name: "/usr/bin/npm" if name == "npm" else None,
    )

    calls = []

    async def fake_run_command(cmd, cwd, timeout, worktree_root):
        calls.append((cmd, cwd))
        return security_tools.ToolResult(True, "found 0 vulnerabilities")

    monkeypatch.setattr(security_tools, "run_command", fake_run_command)
    result = await dependency_audit(str(tmp_path))
    assert result.ok
    assert calls
    assert calls[0][0][:2] == ["npm", "audit"]


# --- http_security_check ---------------------------------------------------


@pytest.mark.asyncio
async def test_http_security_check_invalid_url():
    result = await http_security_check("not-a-url")
    assert not result.ok
    assert "Geçersiz URL" in result.output


@pytest.mark.asyncio
async def test_http_security_check_missing_headers(monkeypatch):
    class FakeResponse:
        status_code = 200
        headers: ClassVar[dict] = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return FakeResponse()

    monkeypatch.setattr(security_tools.httpx, "AsyncClient", FakeClient)
    result = await http_security_check("http://example-test.invalid")
    assert not result.ok
    assert "Eksik güvenlik başlıkları" in result.output


@pytest.mark.asyncio
async def test_http_security_check_all_headers_present(monkeypatch):
    class FakeResponse:
        status_code = 200
        headers: ClassVar[dict] = {h: "1" for h in security_tools.SECURITY_HEADERS}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return FakeResponse()

    monkeypatch.setattr(security_tools.httpx, "AsyncClient", FakeClient)
    # https ile çağırırsak gerçek TLS bağlantısı deneneceğinden http kullanıyoruz.
    result = await http_security_check("http://example-test.invalid")
    assert result.ok
    assert "Tüm standart güvenlik başlıkları mevcut." in result.output


@pytest.mark.asyncio
async def test_http_security_check_http_error(monkeypatch):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            raise httpx.ConnectError("bağlantı reddedildi")

    monkeypatch.setattr(security_tools.httpx, "AsyncClient", FakeClient)
    result = await http_security_check("http://example-test.invalid")
    assert not result.ok
    assert "HTTP isteği başarısız" in result.output


@pytest.mark.asyncio
async def test_http_security_check_tls_failure(monkeypatch):
    class FakeResponse:
        status_code = 200
        headers: ClassVar[dict] = {h: "1" for h in security_tools.SECURITY_HEADERS}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return FakeResponse()

    def fake_create_connection(*args, **kwargs):
        raise OSError("bağlantı zaman aşımı")

    monkeypatch.setattr(security_tools.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(security_tools.socket, "create_connection", fake_create_connection)
    result = await http_security_check("https://example-test.invalid")
    assert not result.ok
    assert "TLS kontrolü başarısız" in result.output


# --- register_tools() / TOOL_REGISTRY entegrasyonu --------------------------
#
# backend/tools/registry.py (ve AgentDef.allowed_tool_roles) henüz bu dalın
# üzerine kurulduğu main'de yok — git_tools/web_tools PR'larıyla birlikte
# geliyor (bkz. Yönetici 2 notu: security_tools merge sırası onlardan sonra).
# Bu testler o bağımlılık merge olup bu dal rebase edilene kadar zarifçe
# atlanır (importorskip); sonrasında gerçek entegrasyon testleri olarak çalışır.


def _skip_if_no_registry():
    return pytest.importorskip("backend.tools.registry")


def test_register_tools_adds_all_four():
    registry = _skip_if_no_registry()
    registry.unregister_all()
    try:
        security_tools.register_tools()
        assert {
            "secret_scan", "static_security_scan", "dependency_audit", "http_security_check",
        } <= set(registry.TOOL_REGISTRY)
    finally:
        registry.unregister_all()


def test_register_tools_read_only_scans_available_to_security_tools_roles():
    registry = _skip_if_no_registry()
    from backend.agents.roles import AGENTS, AgentRole

    registry.unregister_all()
    try:
        security_tools.register_tools()
        for role, defn in AGENTS.items():
            names = {s["function"]["name"] for s in registry.tools_for_role(role)}
            if "security_tools" in defn.allowed_tool_roles:
                assert "secret_scan" in names
                assert "static_security_scan" in names
                assert "dependency_audit" in names
            else:
                assert role == AgentRole.RESEARCHER
                assert "secret_scan" not in names
    finally:
        registry.unregister_all()


def test_register_tools_restricts_http_security_check_to_full_access_roles():
    registry = _skip_if_no_registry()
    from backend.agents.roles import AgentRole

    registry.unregister_all()
    try:
        security_tools.register_tools()
        kk_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.KK)}
        pr_merge_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.PR_MERGE)}
        h3_names = {s["function"]["name"] for s in registry.tools_for_role(AgentRole.H3)}

        assert "http_security_check" not in kk_names
        assert "http_security_check" not in pr_merge_names
        assert "http_security_check" in h3_names
    finally:
        registry.unregister_all()


@pytest.mark.asyncio
async def test_dispatch_tool_call_denies_kk_http_security_check():
    registry = _skip_if_no_registry()
    from backend.agents.roles import AgentRole

    registry.unregister_all()
    try:
        security_tools.register_tools()
        result = await registry.dispatch_tool_call(
            AgentRole.KK, "http_security_check", {"url": "https://example.com"},
        )
        assert not result.ok
        assert result.exit_code == 403
    finally:
        registry.unregister_all()
