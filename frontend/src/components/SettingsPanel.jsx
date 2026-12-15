import React, { useEffect, useState } from "react";
import { KeyRound, Save, ShieldAlert } from "lucide-react";

export default function SettingsPanel() {
  const [configured, setConfigured] = useState(null); // null: yükleniyor, true/false: durum
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState(null); // { kind: "ok"|"error", text }
  const [fullAutonomy, setFullAutonomy] = useState(true);
  const [autonomyBusy, setAutonomyBusy] = useState(false);

  useEffect(() => {
    if (!window.swarm?.getConfig) return;
    window.swarm.getConfig().then(cfg => {
      setConfigured(!!cfg?.backendApiKey);
      setFullAutonomy(cfg?.fullAutonomy !== false);
    });
  }, []);

  async function handleToggleAutonomy() {
    if (!window.swarm?.saveSettings || autonomyBusy) return;
    const next = !fullAutonomy;
    setAutonomyBusy(true);
    try {
      const result = await window.swarm.saveSettings({ fullAutonomy: next });
      if (result?.ok) setFullAutonomy(next);
    } finally {
      setAutonomyBusy(false);
    }
  }

  async function handleSave() {
    if (!value.trim() || !window.swarm?.saveSettings) return;
    setSaving(true);
    setStatus(null);
    try {
      const result = await window.swarm.saveSettings({ backendApiKey: value.trim() });
      if (result?.ok) {
        setConfigured(true);
        setValue("");
        setStatus({ kind: "ok", text: "✓ Kaydedildi. Bağlantı otomatik yenilendi." });
      } else {
        setStatus({ kind: "error", text: result?.error || "Kaydedilemedi." });
      }
    } catch (e) {
      setStatus({ kind: "error", text: e?.message || String(e) });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "auto",
      padding: "24px 32px", background: "var(--bg-deep)" }}>
      <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 16 }}>Ayarlar</h2>

      <div style={{ maxWidth: 480, display: "flex", flexDirection: "column", gap: 10,
        background: "var(--bg-panel)", border: "1px solid var(--border)",
        borderRadius: "var(--radius)", padding: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <KeyRound size={14} color="var(--text-muted)" />
          <span style={{ fontSize: 13, fontWeight: 600 }}>Backend API Key</span>
        </div>
        <span style={{ fontSize: 11, color: "var(--text-dim)", lineHeight: 1.5 }}>
          Bu anahtar artık otomatik yönetiliyor: Auto-Wake ile pod ilk açıldığında
          MertSwarm.exe kendisi üretir ve pod'a (MERT_SWARM_API_KEY) aktarır — elle
          bir şey yapıştırman gerekmez. Buradaki alan sadece RunPod dışında, farklı
          bir backend'e (ör. elle kurduğun bir sunucuya) bağlanmak istediğinde o
          sunucunun kendi anahtarını girmen içindir.
        </span>
        <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11 }}>
          <span style={{ color: "var(--text-dim)" }}>Durum:</span>
          {configured === null ? (
            <span style={{ color: "var(--text-dim)" }}>yükleniyor…</span>
          ) : configured ? (
            <span style={{ color: "var(--green)" }}>● Ayarlı</span>
          ) : (
            <span style={{ color: "var(--red)" }}>○ Ayarlanmadı</span>
          )}
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <input
            type="password"
            value={value}
            onChange={e => setValue(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter") handleSave(); }}
            placeholder="Sadece farklı bir backend kullanıyorsan gir…"
            style={{ flex: 1, background: "var(--bg-hover)", border: "1px solid var(--border)",
              color: "var(--text-main)", borderRadius: "var(--radius-sm)", padding: "8px 10px",
              fontSize: 12, fontFamily: "var(--font-mono)", outline: "none" }}
          />
          <button onClick={handleSave} disabled={!value.trim() || saving} style={{
            display: "flex", alignItems: "center", gap: 6, padding: "8px 14px",
            borderRadius: "var(--radius-sm)", border: "none",
            background: "var(--accent-soft)", color: "#fff", fontSize: 12,
            cursor: (!value.trim() || saving) ? "default" : "pointer",
            opacity: (!value.trim() || saving) ? 0.5 : 1,
          }}>
            <Save size={13} />{saving ? "Kaydediliyor…" : "Kaydet"}
          </button>
        </div>
        {status && (
          <span style={{ fontSize: 11, color: status.kind === "error" ? "var(--red)" : "var(--green)" }}>
            {status.text}
          </span>
        )}
      </div>

      <div style={{ maxWidth: 480, display: "flex", flexDirection: "column", gap: 10,
        background: "var(--bg-panel)", border: "1px solid var(--border)",
        borderRadius: "var(--radius)", padding: 16, marginTop: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <ShieldAlert size={14} color="var(--text-muted)" />
          <span style={{ fontSize: 13, fontWeight: 600 }}>Tam Otonom Mod (Onaysız Çalış)</span>
        </div>
        <span style={{ fontSize: 11, color: "var(--text-dim)", lineHeight: 1.5 }}>
          Açıkken ajanlar bu bilgisayarda dosya okuma/yazma/düzenleme/silme ve
          terminal komutu çalıştırabilir — her işlem için tek tek onay
          SORULMAZ. Tek sınır: Windows sistem dizini (C:\Windows, System32)
          her zaman korumalıdır. Kapatırsan yerel yürütme köprüsü tamamen
          devre dışı kalır.
        </span>
        <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: autonomyBusy ? "default" : "pointer" }}>
          <input type="checkbox" checked={fullAutonomy} disabled={autonomyBusy}
            onChange={handleToggleAutonomy} style={{ width: 16, height: 16 }} />
          <span style={{ fontSize: 12, color: fullAutonomy ? "var(--green)" : "var(--text-muted)" }}>
            {fullAutonomy ? "● Açık — onaysız çalışıyor" : "○ Kapalı — yerel yürütme devre dışı"}
          </span>
        </label>
      </div>
    </div>
  );
}
