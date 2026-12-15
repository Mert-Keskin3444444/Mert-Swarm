import React, { useEffect, useState } from "react";
import { Cpu, HardDrive, RefreshCw, Activity, DollarSign, Sparkles, CheckCircle2, AlertTriangle, Terminal } from "lucide-react";
import ModelSelector from "./ModelSelector";

function getApiKey() {
  try {
    const p = new URLSearchParams(window.location.search).get("api_key");
    if (p) return p;
    return localStorage.getItem("mert_swarm_api_key") || "";
  } catch { return ""; }
}

export default function RunPodPanel() {
  const [health, setHealth] = useState(null);
  const [loading, setLoading] = useState(false);
  const [lessons, setLessons] = useState([]);
  const [auditRes, setAuditRes] = useState(null);
  const [auditing, setAuditing] = useState(false);
  const [vllmLogs, setVllmLogs] = useState("");
  const [logsLoading, setLogsLoading] = useState(false);

  async function fetchVllmLogs() {
    const key = getApiKey();
    if (!key) return;
    setLogsLoading(true);
    try {
      const res = await fetch("/api/vllm/logs?lines=60", { headers: { "x-api-key": key } });
      if (res.ok) {
        const data = await res.json();
        setVllmLogs(data.logs || data.content || JSON.stringify(data, null, 2));
      }
    } catch { /* ignore */ } finally {
      setLogsLoading(false);
    }
  }

  async function fetchLessons() {
    const key = getApiKey();
    if (!key) return;
    try {
      const res = await fetch("/api/evolve/lessons", { headers: { "x-api-key": key } });
      if (res.ok) {
        const data = await res.json();
        setLessons(data.lessons || []);
      }
    } catch { /* ignore */ }
  }

  async function runAudit() {
    const key = getApiKey();
    setAuditing(true);
    try {
      const res = await fetch("/api/evolve/audit", {
        method: "POST",
        headers: key ? { "x-api-key": key } : {},
      });
      if (res.ok) {
        setAuditRes(await res.json());
        fetchLessons();
      }
    } catch {
      setAuditRes({ ok: false, checks: [{ name: "Bağlantı", ok: false, output: "Sunucuya ulaşılamadı" }] });
    } finally {
      setAuditing(false);
    }
  }

  async function fetchHealth() {
    setLoading(true);
    try {
      const res = await fetch("/health");
      if (res.ok) setHealth(await res.json());
    } catch {
      setHealth({ status: "offline", vllm_ready: false });
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchHealth();
    fetchLessons();
    fetchVllmLogs();
    const t = setInterval(fetchHealth, 8000);
    return () => clearInterval(t);
  }, []);

  const ready = Boolean(health?.vllm_ready);

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "28px 32px", maxWidth: 960, width: "100%", margin: "0 auto" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 24 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700, letterSpacing: "-0.4px", marginBottom: 4 }}>RunPod A40 & GPU Yönetimi</h1>
          <p style={{ fontSize: 13, color: "var(--text-muted)" }}>Canlı GPU durumu, vLLM motoru ve model seçimi.</p>
        </div>
        <button
          onClick={fetchHealth}
          disabled={loading}
          style={{
            display: "flex", alignItems: "center", gap: 6, padding: "8px 14px",
            borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
            background: "var(--bg-card)", color: "var(--text-main)", fontSize: 13, cursor: "pointer",
          }}
        >
          <RefreshCw size={14} /> Yenile
        </button>
      </div>

      {/* Durum Kartları */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))", gap: 14, marginBottom: 24 }}>
        <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--text-muted)", fontSize: 12, marginBottom: 8 }}>
            <Activity size={15} /> vLLM Motoru
          </div>
          <div style={{ fontSize: 16, fontWeight: 700, color: ready ? "var(--green)" : "var(--yellow, #f59e0b)" }}>
            {ready ? "● Hazır (Aktif)" : "◌ Yükleniyor..."}
          </div>
        </div>

        <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--text-muted)", fontSize: 12, marginBottom: 8 }}>
            <Cpu size={15} /> GPU Donanımı
          </div>
          <div style={{ fontSize: 16, fontWeight: 700 }}>NVIDIA A40 48 GB</div>
        </div>

        <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--text-muted)", fontSize: 12, marginBottom: 8 }}>
            <DollarSign size={15} /> Saatlik Maliyet
          </div>
          <div style={{ fontSize: 16, fontWeight: 700 }}>$0.59 / saat</div>
        </div>

        <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--text-muted)", fontSize: 12, marginBottom: 8 }}>
            <HardDrive size={15} /> Kalıcı Volume
          </div>
          <div style={{ fontSize: 16, fontWeight: 700 }}>600 GB (CA-MTL-1)</div>
        </div>
      </div>

      {health?.vllm_stage && (
        <div style={{
          background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)",
          padding: "12px 16px", marginBottom: 24, fontSize: 12, color: "var(--text-muted)", fontFamily: "monospace",
        }}>
          Son vLLM Aşaması: {health.vllm_stage}
        </div>
      )}

      {/* Model Seçici */}
      <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 16, marginBottom: 24 }}>
        <h2 style={{ fontSize: 14, fontWeight: 600, marginBottom: 12 }}>Aktif LLM Modeli</h2>
        <ModelSelector />
      </div>

      {/* Faz 5: Otonom Evrim & Öz-Denetim */}
      <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 18, marginBottom: 24 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Sparkles size={16} color="var(--accent)" />
            <h2 style={{ fontSize: 15, fontWeight: 700 }}>Otonom Evrim & Kalıcı Hafıza (Faz 5)</h2>
          </div>
          <button
            onClick={runAudit}
            disabled={auditing}
            style={{
              display: "flex", alignItems: "center", gap: 6, padding: "8px 14px",
              borderRadius: "var(--radius-sm)", border: "none", background: "var(--accent)",
              color: "#fff", fontSize: 12, fontWeight: 600, cursor: auditing ? "default" : "pointer",
              opacity: auditing ? 0.7 : 1,
            }}
          >
            {auditing ? "Taranıyor..." : "Öz-Denetim Başlat"}
          </button>
        </div>

        {auditRes && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 16 }}>
            {(auditRes.checks || []).map((c, idx) => (
              <div key={idx} style={{
                display: "flex", alignItems: "center", gap: 8, padding: "8px 12px",
                borderRadius: "var(--radius-sm)", background: "var(--bg-deep)", border: "1px solid var(--border)", fontSize: 12,
              }}>
                {c.ok ? <CheckCircle2 size={15} color="var(--green)" /> : <AlertTriangle size={15} color="var(--red)" />}
                <span style={{ fontWeight: 600 }}>{c.name}</span>
                <span style={{ marginLeft: "auto", color: c.ok ? "var(--green)" : "var(--red)" }}>
                  {c.ok ? "GEÇTİ" : `HATA (exit ${c.exit_code})`}
                </span>
              </div>
            ))}
          </div>
        )}

        <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 8 }}>
          Öğrenilmiş Kalıcı Dersler ({lessons.length}) — tüm 12 ajanın sistem prompt'una otomatik beslenir:
        </div>
        {lessons.length === 0 ? (
          <div style={{ fontSize: 12, color: "var(--text-dim)", padding: "10px 12px", background: "var(--bg-deep)", borderRadius: "var(--radius-sm)" }}>
            Henüz kayıtlı ders yok. Ajanlar bug çözdükçe veya öz-denetim çalıştıkça burada birikecek.
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {lessons.map((l) => (
              <div key={l.id} style={{
                fontSize: 12, padding: "8px 12px", background: "var(--bg-deep)",
                borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
              }}>
                <span style={{ color: "var(--accent)", fontWeight: 600 }}>[{l.agent}]</span>{" "}
                <span>{l.content}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Canlı vLLM & Sunucu Konsolu */}
      <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 18 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Terminal size={15} color="var(--accent)" />
            <h2 style={{ fontSize: 14, fontWeight: 700 }}>Canlı vLLM Konsolu</h2>
          </div>
          <button
            onClick={fetchVllmLogs}
            disabled={logsLoading}
            style={{
              display: "flex", alignItems: "center", gap: 5, padding: "5px 10px",
              borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
              background: "var(--bg-deep)", color: "var(--text-muted)", fontSize: 11, cursor: "pointer",
            }}
          >
            <RefreshCw size={12} /> Logları Yenile
          </button>
        </div>
        <pre style={{ margin: 0, fontSize: 11, maxHeight: 220, overflowY: "auto", background: "var(--bg-deep)" }}>
          {vllmLogs || "Log bekleniyor..."}
        </pre>
      </div>
    </div>
  );
}
