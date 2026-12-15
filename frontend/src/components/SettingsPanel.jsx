import React, { useEffect, useState } from "react";
import { KeyRound, Save, ShieldAlert, Power, Settings2, Info } from "lucide-react";

function Switch({ checked, disabled, onChange }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={onChange}
      style={{
        width: 40, height: 22, borderRadius: 11, border: "none", flexShrink: 0,
        background: checked ? "var(--accent-soft)" : "var(--bg-hover)",
        position: "relative", cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.6 : 1, transition: `background 0.15s var(--ease)`,
        boxShadow: "inset 0 0 0 1px var(--border)",
      }}>
      <span style={{
        position: "absolute", top: 2, left: checked ? 20 : 2, width: 18, height: 18,
        borderRadius: "50%", background: "#fff", transition: `left 0.15s var(--ease)`,
        boxShadow: "var(--shadow-sm)",
      }} />
    </button>
  );
}

function SectionCard({ icon: Icon, iconColor, title, description, children }) {
  return (
    <div style={{ maxWidth: 560, display: "flex", flexDirection: "column", gap: 12,
      background: "var(--bg-panel)", border: "1px solid var(--border)",
      borderRadius: "var(--radius-lg)", padding: 20, boxShadow: "var(--shadow-sm)" }}>
      <div style={{ display: "flex", alignItems: "flex-start", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "center",
          width: 32, height: 32, borderRadius: "var(--radius-sm)", flexShrink: 0,
          background: "var(--bg-hover)" }}>
          <Icon size={16} color={iconColor || "var(--accent)"} />
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 4, paddingTop: 2 }}>
          <span style={{ fontSize: 14, fontWeight: 700 }}>{title}</span>
          {description && (
            <span style={{ fontSize: 12, color: "var(--text-dim)", lineHeight: 1.6 }}>{description}</span>
          )}
        </div>
      </div>
      {children}
    </div>
  );
}

function ToggleRow({ label, hint, checked, disabled, onChange, activeColor = "var(--green)" }) {
  return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
      gap: 12, padding: "10px 12px", background: "var(--bg-hover)",
      borderRadius: "var(--radius-sm)" }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <span style={{ fontSize: 12, fontWeight: 600 }}>{label}</span>
        {hint && <span style={{ fontSize: 11, color: checked ? activeColor : "var(--text-muted)" }}>{hint}</span>}
      </div>
      <Switch checked={checked} disabled={disabled} onChange={onChange} />
    </div>
  );
}

export default function SettingsPanel() {
  const [configured, setConfigured] = useState(null); // null: yükleniyor, true/false: durum
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState(null); // { kind: "ok"|"error", text }
  const [fullAutonomy, setFullAutonomy] = useState(true);
  const [autonomyBusy, setAutonomyBusy] = useState(false);
  const [stopOnClose, setStopOnClose] = useState(true);
  const [stopOnCloseBusy, setStopOnCloseBusy] = useState(false);

  useEffect(() => {
    if (!window.swarm?.getConfig) return;
    window.swarm.getConfig().then(cfg => {
      setConfigured(!!cfg?.backendApiKey);
      setFullAutonomy(cfg?.fullAutonomy !== false);
      setStopOnClose(cfg?.stopOnClose !== false);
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

  async function handleToggleStopOnClose() {
    if (!window.swarm?.saveSettings || stopOnCloseBusy) return;
    const next = !stopOnClose;
    setStopOnCloseBusy(true);
    try {
      const result = await window.swarm.saveSettings({ stopOnClose: next });
      if (result?.ok) setStopOnClose(next);
    } finally {
      setStopOnCloseBusy(false);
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
      padding: "28px 36px", background: "var(--bg-deep)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 4 }}>
        <Settings2 size={20} color="var(--accent)" />
        <h2 style={{ fontSize: 20, fontWeight: 800, letterSpacing: "-0.3px" }}>Ayarlar</h2>
      </div>
      <span style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 20 }}>
        Bağlantı, otonomi ve pod davranışıyla ilgili tercihlerin burada.
      </span>

      <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <SectionCard icon={KeyRound} title="Backend API Key"
          description="Bu anahtar artık otomatik yönetiliyor: Auto-Wake ile pod ilk açıldığında MertSwarm.exe kendisi üretir ve pod'a aktarır — elle bir şey yapıştırman gerekmez. Buradaki alan sadece RunPod dışında, farklı bir backend'e bağlanmak istediğinde o sunucunun kendi anahtarını girmen içindir.">
          <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11 }}>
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
                color: "var(--text-main)", borderRadius: "var(--radius-sm)", padding: "9px 11px",
                fontSize: 12, fontFamily: "var(--font-mono)", outline: "none" }}
            />
            <button onClick={handleSave} disabled={!value.trim() || saving} style={{
              display: "flex", alignItems: "center", gap: 6, padding: "9px 16px",
              borderRadius: "var(--radius-sm)", border: "none",
              background: "var(--accent-soft)", color: "#fff", fontSize: 12, fontWeight: 600,
              cursor: (!value.trim() || saving) ? "default" : "pointer",
              opacity: (!value.trim() || saving) ? 0.5 : 1,
              transition: "opacity 0.15s var(--ease)",
            }}>
              <Save size={13} />{saving ? "Kaydediliyor…" : "Kaydet"}
            </button>
          </div>
          {status && (
            <span style={{ fontSize: 11, color: status.kind === "error" ? "var(--red)" : "var(--green)" }}>
              {status.text}
            </span>
          )}
        </SectionCard>

        <SectionCard icon={ShieldAlert} iconColor="var(--yellow)" title="Tam Otonom Mod (Onaysız Çalış)"
          description="Açıkken ajanlar bu bilgisayarda dosya okuma/yazma/düzenleme/silme ve terminal komutu çalıştırabilir — her işlem için tek tek onay SORULMAZ. Tek sınır: Windows sistem dizini (C:\Windows, System32) her zaman korumalıdır.">
          <ToggleRow
            label="Onaysız çalış"
            hint={fullAutonomy ? "● Açık — yerel yürütme köprüsü aktif" : "○ Kapalı — yerel yürütme devre dışı"}
            checked={fullAutonomy} disabled={autonomyBusy} onChange={handleToggleAutonomy}
            activeColor="var(--yellow)"
          />
        </SectionCard>

        <SectionCard icon={Power} title="Kapanışta RunPod'u Durdur"
          description="Açıkken, MertSwarm.exe'yi kapattığında pod otomatik durdurulur ($0'a düşer). Kapatırsan pod, backend'deki 30 dakikalık boşta kalma zamanlayıcısı çalışana kadar açık kalmaya devam eder.">
          <ToggleRow
            label="Kapanışta durdur"
            hint={stopOnClose ? "● Açık — uygulama kapanınca pod durur" : "○ Kapalı — pod açık kalmaya devam eder"}
            checked={stopOnClose} disabled={stopOnCloseBusy} onChange={handleToggleStopOnClose}
          />
        </SectionCard>

        <div style={{ maxWidth: 560, display: "flex", alignItems: "center", gap: 8,
          padding: "10px 14px", color: "var(--text-dim)", fontSize: 11 }}>
          <Info size={13} />
          <span>MertSwarm Desktop — güncellemeler otomatik indirilip uygulanır, elle bir şey yapman gerekmez.</span>
        </div>
      </div>
    </div>
  );
}
