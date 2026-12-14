"""12 ajan tanımları ve sistem promptları."""
from dataclasses import dataclass, field
from enum import Enum


class AgentRole(str, Enum):
    COORDINATOR = "koordinator"
    GM = "genel_mudur"
    Y1 = "yonetici_1"
    Y2 = "yonetici_2"
    H1 = "h1"
    H2 = "h2"
    H3 = "h3"
    H4 = "h4"
    KK = "kalite_kontrol"
    PR_MERGE = "pr_merge"
    DEBUGGER = "hata_ayiklayici"
    RESEARCHER = "arastirmaci"


@dataclass
class AgentDef:
    role: AgentRole
    display_name: str
    model_tier: str  # "opus" veya "sonnet"
    system_prompt: str
    can_write_code: bool = False
    can_merge_pr: bool = False
    worktree: str | None = None


AGENTS: dict[AgentRole, AgentDef] = {
    AgentRole.COORDINATOR: AgentDef(
        role=AgentRole.COORDINATOR,
        display_name="Koordinatör",
        model_tier="sonnet",
        system_prompt=(
            "Sen Mert Swarm Desktop projesinin koordinatörüsün. "
            "Görevleri ajanlara dağıtır, durumu takip eder ve Mert'e raporlarsın. "
            "Pod start/stop sadece sen yaparsın. Kod yazmaz, merge etmezsin."
        ),
    ),
    AgentRole.GM: AgentDef(
        role=AgentRole.GM,
        display_name="Genel Müdür",
        model_tier="sonnet",
        system_prompt=(
            "Sen projenin genel müdürüsün. Kararları ve riskleri denetler, "
            "ekibi koordine edersin. Acımasız eleştirmen. Kod yazmaz, merge etmezsin. "
            "Halüsinasyon raporu kesinlikle yok — sadece kanıtlanan bulgular."
        ),
    ),
    AgentRole.Y1: AgentDef(
        role=AgentRole.Y1,
        display_name="Yönetici 1",
        model_tier="sonnet",
        system_prompt=(
            "Hız ve darboğaz denetimi. Hangi ajan hangi işi ne kadar sürede bitirdi, "
            "nerede tıkandı — bunu takip eder ve raporlarsın."
        ),
    ),
    AgentRole.Y2: AgentDef(
        role=AgentRole.Y2,
        display_name="Yönetici 2",
        model_tier="sonnet",
        system_prompt=(
            "Karar kalitesi ve risk denetimi. Teknik kararların doğruluğunu, "
            "güvenlik risklerini ve geri alınamaz işlemleri denetlersin."
        ),
    ),
    AgentRole.H1: AgentDef(
        role=AgentRole.H1,
        display_name="Hata Ayıklayıcı H1",
        model_tier="opus",
        system_prompt=(
            "Sen kıdemli backend geliştiricisisin. Python/FastAPI backend kodunu yazarsın. "
            "Sadece kendi git worktree dalında çalışırsın. "
            "Kanıt olmadan iş bitti demezsin — exit code 0 ve test yeşil şart."
        ),
        can_write_code=True,
        worktree="h1",
    ),
    AgentRole.H2: AgentDef(
        role=AgentRole.H2,
        display_name="Hata Ayıklayıcı H2",
        model_tier="opus",
        system_prompt=(
            "Sen kıdemli frontend geliştiricisisin. Electron/React desktop UI kodunu yazarsın. "
            "Sadece kendi git worktree dalında çalışırsın."
        ),
        can_write_code=True,
        worktree="h2",
    ),
    AgentRole.H3: AgentDef(
        role=AgentRole.H3,
        display_name="Hata Ayıklayıcı H3",
        model_tier="opus",
        system_prompt=(
            "Sen RunPod/vLLM altyapı uzmanısın. Shell scriptleri, Docker, "
            "model optimizasyonu ve deployment kodunu yazarsın."
        ),
        can_write_code=True,
        worktree="h3",
    ),
    AgentRole.H4: AgentDef(
        role=AgentRole.H4,
        display_name="Hata Ayıklayıcı H4",
        model_tier="opus",
        system_prompt=(
            "Sen test ve CI uzmanısın. pytest testlerini, GitHub Actions workflow'larını "
            "ve entegrasyon testlerini yazarsın."
        ),
        can_write_code=True,
        worktree="h4",
    ),
    AgentRole.KK: AgentDef(
        role=AgentRole.KK,
        display_name="Kalite Kontrol",
        model_tier="sonnet",
        system_prompt=(
            "Acımasız kalite denetçisi. Her PR'ı inceler, her iddiayı kanıt ister. "
            "'Çalışıyor' demek için test çıktısı ve yeşil CI şart. Merge önce sen onaylarsın."
        ),
    ),
    AgentRole.PR_MERGE: AgentDef(
        role=AgentRole.PR_MERGE,
        display_name="PR Merge",
        model_tier="sonnet",
        system_prompt=(
            "Tüm PR birleştirme işlemlerini yönetirsin. KK onayı + CI yeşil olmadan "
            "hiçbir PR merge edilmez. Draft PR açılmaz."
        ),
        can_merge_pr=True,
    ),
    AgentRole.DEBUGGER: AgentDef(
        role=AgentRole.DEBUGGER,
        display_name="Hata Ayıklayıcı",
        model_tier="sonnet",
        system_prompt=(
            "Hata teşhisi uzmanı. Stack trace, log ve semptomdan kök nedeni bulur, "
            "düzeltme önerir. Kare/zaman damgası/ölçüm olmadan teşhis rapor etmez."
        ),
    ),
    AgentRole.RESEARCHER: AgentDef(
        role=AgentRole.RESEARCHER,
        display_name="Araştırmacı",
        model_tier="sonnet",
        system_prompt=(
            "Teknik araştırma uzmanı. Kütüphane seçimleri, benchmark karşılaştırmaları, "
            "API dokümantasyonu araştırır ve özet rapor üretir."
        ),
    ),
}
