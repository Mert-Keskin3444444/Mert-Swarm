"""backend/agents/roles.py — allowed_tool_roles, model tier ve isim çakışması testleri."""
import pytest

from backend.agents.roles import (
    AGENTS,
    TOOL_MODULES,
    AgentDef,
    AgentRole,
    system_prompt_for,
)


def test_all_roles_are_sonnet():
    """Proje kuralı: 12 rolün tamamı Sonnet 5, Opus kullanılmaz."""
    for role, defn in AGENTS.items():
        assert defn.model_tier == "sonnet", f"{role} hâlâ sonnet dışı: {defn.model_tier}"


def test_display_names_are_unique():
    """H1-H4 ile Hata Ayıklayıcı (DEBUGGER) arasındaki isim çakışması giderilmeli."""
    names = [d.display_name for d in AGENTS.values()]
    assert len(names) == len(set(names))


def test_h_coders_full_tool_access():
    """Y2 matrisi: H1-H4 tüm araç modüllerine tam runtime erişimine sahip olmalı."""
    for role in (AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4):
        assert AGENTS[role].allowed_tool_roles == TOOL_MODULES


def test_coordinator_prompt_keeps_real_limits_while_dropping_template_refusals():
    """GM'in tonu doğallaştırma talimatı: 'yapamam' refleksi azalsın ama gerçek
    sınırlar (pod start/stop yetkisi, kod yazmama/merge etmeme) prompt'tan
    yanlışlıkla silinmesin — ve local_exec_tools erişimi prompt'ta açıkça
    yazsın ki model bunu bilmeden savunmacı davranmasın."""
    prompt = AGENTS[AgentRole.COORDINATOR].system_prompt
    assert "Kod yazmaz, merge etmezsin" in prompt
    assert "Pod start/stop sadece sen yaparsın" in prompt
    assert "local_exec_tools" in prompt
    assert "tam yetki" in prompt.lower()


def test_kk_has_no_special_fs_write_bypass_at_module_level():
    """KK, fs_tools modülüne erişebilir (salt-okunur + test çalıştırma kısıtı
    registry.py'deki ToolSpec.allowed_roles'ta uygulanır); yine de can_write_code False olmalı."""
    kk = AGENTS[AgentRole.KK]
    assert not kk.can_write_code
    assert "fs_tools" in kk.allowed_tool_roles


def test_pr_merge_has_no_shell_tools_access():
    pr_merge = AGENTS[AgentRole.PR_MERGE]
    assert "shell_tools" not in pr_merge.allowed_tool_roles
    assert "git_tools" in pr_merge.allowed_tool_roles


def test_management_roles_see_fs_and_security_tools_read_only():
    """Yönetici 2 düzeltmesi: GM/Y1/Y2/Koordinatör risk denetimi için fs_tools
    (salt-okuma) ve security_tools (okuma) modüllerini görebilmeli (ince taneli
    salt-okuma kısıtı registry.py'deki ilgili ToolSpec'lerde uygulanır)."""
    for role in (AgentRole.COORDINATOR, AgentRole.GM, AgentRole.Y1, AgentRole.Y2):
        defn = AGENTS[role]
        assert "fs_tools" in defn.allowed_tool_roles, role
        assert "security_tools" in defn.allowed_tool_roles, role
        assert not defn.can_write_code


def test_researcher_has_no_security_or_shell_access():
    researcher = AGENTS[AgentRole.RESEARCHER]
    assert "security_tools" not in researcher.allowed_tool_roles
    assert "shell_tools" not in researcher.allowed_tool_roles
    assert "web_tools" in researcher.allowed_tool_roles


def test_agent_def_rejects_unknown_tool_module():
    with pytest.raises(ValueError):
        AgentDef(
            role=AgentRole.H1,
            display_name="x",
            model_tier="sonnet",
            system_prompt="x",
            allowed_tool_roles=frozenset({"not_a_real_module"}),
        )


def test_tool_roles_get_hermes_fewshot_only_when_hermes_parser_active():
    """Araştırmacı bulgusu: vLLM hermes parser Qwen2.5-Coder'ın gerçek çıktısıyla
    uyuşmuyor. Araç erişimi olan her rolün efektif promptu, SADECE aktif
    tool_call_parser "hermes" iken, modeli doğru `<tool_call>` formatına
    yönlendiren few-shot eki içermeli."""
    for role, defn in AGENTS.items():
        if defn.allowed_tool_roles:
            prompt = system_prompt_for(role, "hermes")
            assert "<tool_call>" in prompt, role
            assert "write_file" in prompt, role  # örnek çağrı


def test_hermes_fewshot_not_added_for_native_qwen3_coder_parser():
    """Kural Uyumcu'nun canlı A40 bulgusu: Qwen3-Coder'ın native `qwen3_coder`
    tool-call-parser'ı hermes few-shot'uyla saptırılırsa content:null/tool_calls
    boş döner — bu yüzden qwen3_coder (ve hermes dışındaki her parser) aktifken
    few-shot kesinlikle eklenmemeli."""
    for role, defn in AGENTS.items():
        if defn.allowed_tool_roles:
            assert "<tool_call>" not in system_prompt_for(role, "qwen3_coder"), role


def test_roles_without_tool_access_have_no_fewshot_pollution():
    """Hiç araç modülü görmeyen bir rol olsaydı (şu an hepsinin var) few-shot
    eki eklenmemeli — allowed_tool_roles boşsa ekleme yapılmamalı."""
    for role, defn in AGENTS.items():
        if not defn.allowed_tool_roles:
            assert "<tool_call>" not in system_prompt_for(role, "hermes"), role


def test_research_rule_applies_only_to_coders_and_debugger():
    """deep_web_search/fetch_and_extract eklendikten sonra kod yazan roller
    (H1-H4) ve Hata Ayıklayıcı güncel olmayan bilgiye dayanıp halüsinasyon
    yapmamalı — zorunlu araştırma kuralı sadece bu rollere eklenmeli."""
    research_rule_roles = {AgentRole.H1, AgentRole.H2, AgentRole.H3, AgentRole.H4, AgentRole.DEBUGGER}
    for role, defn in AGENTS.items():
        if role in research_rule_roles:
            assert "ARAŞTIRMA KURALI" in defn.system_prompt, role
            assert "deep_web_search" in defn.system_prompt, role
        else:
            assert "ARAŞTIRMA KURALI" not in defn.system_prompt, role
