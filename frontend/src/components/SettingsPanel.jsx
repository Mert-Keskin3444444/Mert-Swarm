import React, { useEffect, useRef, useState } from "react";
import {
  KeyRound, Save, ShieldAlert, Power, Settings2, Mic, MicOff,
  Palette, Sliders, RefreshCw, CheckCircle2, Volume2,
} from "lucide-react";

const TABS = [
  { id: "general",    icon: Sliders,     label: "Genel" },
  { id: "voice",      icon: Mic,         label: "Ses & Mikrofon" },
  { id: "appearance", icon: Palette,     label: "Görünüm" },
  { id: "autonomy",   icon: ShieldAlert, label: "Otonom Mod & Güvenlik" },
  { id: "connection", icon: KeyRound,    label: "Bağlantı & API" },
];

function Switch({ checked, disabled, onChange }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={onChange}
      style={{
        width: 42, height: 24, borderRadius: 99, border: "none", flexShrink: 0,
        background: checked ? "var(--accent-soft)" : "var(--bg-hover)",
        position: "relative", cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.6 : 1, transition: "background 0.16s var(--ease)",
        boxShadow: "inset 0 0 0 1px var(--border)",
      }}
    >
      <span style={{
        position: "absolute", top: 3, left: checked ? 21 : 3, width: 18, height: 18,
        borderRadius: "50%", background: "#fff", transition: "left 0.16s var(--ease)",
        boxShadow: "var(--shadow-sm)",
      }} />
    </button>
  );
}

function Card({ title, description, children }) {
  return (
    <div style={{
      background: "var(--bg-card)", border: "1px solid var(--border)",
      borderRadius: "var(--radius-lg)", padding: 20, display: "flex",
      flexDirection: "column", gap: 14, boxShadow: "var(--shadow-sm)",
    }}>
      <div>
        <div style={{ fontSize: 15, fontWeight: 700, marginBottom: 3 }}>{title}</div>
        {description && (
          <div style={{ fontSize: 12, color: "var(--text-muted)", lineHeight: 1.55 }}>{description}</div>
        )}
      </div>
      {children}
    </div>
  );
}

function SettingRow({ label, hint, control }) {
  return (
    <div style={{
      display: "flex", alignItems: "center", justifyContent: "space-between", gap: 14,
      padding: "11px 14px", background: "var(--bg-deep)", borderRadius: "var(--radius-sm)",
      border: "1px solid var(--border)",
    }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <span style={{ fontSize: 13, fontWeight: 600 }}>{label}</span>
        {hint && <span style={{ fontSize: 11, color: "var(--text-muted)" }}>{hint}</span>}
      </div>
      {control}
    </div>
  );
}

export default function SettingsPanel() {
  const [tab, setTab] = useState("general");
  const [configured, setConfigured] = useState(null);
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState(null);
  const [fullAutonomy, setFullAutonomy] = useState(true);
  const [autonomyBusy, setAutonomyBusy] = useState(false);
  const [stopOnClose, setStopOnClose] = useState(true);
  const [stopOnCloseBusy, setStopOnCloseBusy] = useState(false);

  // Ses & Mikrofon tercihleri
  const [mics, setMics] = useState([]);
  const [selectedMic, setSelectedMic] = useState(() => localStorage.getItem("mert_swarm_mic_id") || "");
  const [voiceLang, setVoiceLang] = useState(() => localStorage.getItem("mert_swarm_voice_lang") || "tr-TR");
  const [micTesting, setMicTesting] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [micError, setMicError] = useState("");
  const micStreamRef = useRef(null);
  const rafRef = useRef(null);

  // Görünüm tercihleri
  const [fontSize, setFontSize] = useState(() => localStorage.getItem("mert_swarm_font_size") || "14");
  const [enterToSend, setEnterToSend] = useState(() => localStorage.getItem("mert_swarm_enter_send") !== "0");

  useEffect(() => {
    if (!window.swarm?.getConfig) return;
    window.swarm.getConfig().then((cfg) => {
      setConfigured(!!cfg?.backendApiKey);
      setFullAutonomy(cfg?.fullAutonomy !== false);
      setStopOnClose(cfg?.stopOnClose !== false);
    });
  }, []);

  useEffect(() => {
    document.documentElement.style.fontSize = `${fontSize}px`;
    try { localStorage.setItem("mert_swarm_font_size", fontSize); } catch { /* ignore */ }
  }, [fontSize]);

  useEffect(() => () => stopMicTest(), []);

  async function refreshMics() {
    setMicError("");
    if (!navigator.mediaDevices?.enumerateDevices) {
      setMicError("Bu ortamda mikrofon cihaz listesi desteklenmiyor.");
      return;
    }
    try {
      // Etiketleri görmek için kısa izin iste
      const s = await navigator.mediaDevices.getUserMedia({ audio: true });
      s.getTracks().forEach((t) => t.stop());
      const devs = await navigator.mediaDevices.enumerateDevices();
      const audioInputs = devs.filter((d) => d.kind === "audioinput");
      setMics(audioInputs);
      if (!selectedMic && audioInputs[0]?.deviceId) {
        setSelectedMic(audioInputs[0].deviceId);
        try { localStorage.setItem("mert_swarm_mic_id", audioInputs[0].deviceId); } catch { /* ignore */ }
      }
    } catch {
      setMicError("Mikrofon izni reddedildi veya bağlı mikrofon bulunamadı.");
    }
  }

  async function startMicTest() {
    setMicError("");
    try {
      const constraints = selectedMic ? { audio: { deviceId: { exact: selectedMic } } } : { audio: true };
      const stream = await navigator.mediaDevices.getUserMedia(constraints);
      micStreamRef.current = stream;
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      src.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);
      setMicTesting(true);
      const tick = () => {
        analyser.getByteFrequencyData(data);
        const avg = data.reduce((a, b) => a + b, 0) / data.length;
        setMicLevel(Math.min(100, Math.round((avg / 128) * 100)));
        rafRef.current = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      setMicError("Mikrofon testi başlatılamadı — cihaz iznini kontrol et.");
    }
  }

  function stopMicTest() {
    if (rafRef.current) cancelAnimationFrame(rafRef.current);
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
    }
    setMicTesting(false);
    setMicLevel(0);
  }

  async function handleToggleAutonomy() {
    if (!window.swarm?.saveSettings || autonomyBusy) return;
    const next = !fullAutonomy;
    setAutonomyBusy(true);
    try {
      const result = await window.swarm.saveSettings({ fullAutonomy: next });
      if (result?.ok) setFullAutonomy(next);
    } finally { setAutonomyBusy(false); }
  }

  async function handleToggleStopOnClose() {
    if (!window.swarm?.saveSettings || stopOnCloseBusy) return;
    const next = !stopOnClose;
    setStopOnCloseBusy(true);
    try {
      const result = await window.swarm.saveSettings({ stopOnClose: next });
      if (result?.ok) setStopOnClose(next);
    } finally { setStopOnCloseBusy(false); }
  }

  async function handleSaveKey() {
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
    } finally { setSaving(false); }
  }

  return (
    <div style={{ flex: 1, display: "flex", overflow: "hidden", background: "var(--bg-deep)" }}>
      {/* Sol Kategori Menüsü (Claude Desktop Stili) */}
      <div style={{
        width: 220, minWidth: 220, borderRight: "1px solid var(--border)",
        background: "var(--bg-panel)", padding: "24px 12px", display: "flex", flexDirection: "column", gap: 4,
      }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "0 10px 16px" }}>
          <Settings2 size={18} color="var(--accent)" />
          <span style={{ fontSize: 16, fontWeight: 800, letterSpacing: "-0.3px" }}>Ayarlar</span>
        </div>
        {TABS.map(({ id, icon: Icon, label }) => {
          const active = tab === id;
          return (
            <button
              key={id}
              onClick={() => setTab(id)}
              style={{
                display: "flex", alignItems: "center", gap: 9, padding: "9px 12px",
                borderRadius: "var(--radius-sm)", border: "none", textAlign: "left", width: "100%",
                background: active ? "var(--bg-hover)" : "transparent",
                color: active ? "var(--text-main)" : "var(--text-muted)",
                fontSize: 13, fontWeight: active ? 600 : 500, cursor: "pointer",
              }}
            >
              <Icon size={15} color={active ? "var(--accent)" : "currentColor"} />
              <span>{label}</span>
            </button>
          );
        })}
      </div>

      {/* Sağ İçerik Alanı */}
      <div style={{ flex: 1, overflowY: "auto", padding: "28px 36px", maxWidth: 740 }}>
        {tab === "general" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
            <Card title="Genel Tercihler" description="Uygulamanın açılış, kapanış ve sohbet kısayol davranışlarını yönet.">
              <SettingRow
                label="Kapatınca RunPod Pod'unu Durdur"
                hint={stopOnClose ? "Aktif: MertSwarm.exe kapanınca pod durur ($0/saat)." : "Kapalı: 30 dk boşta kalınca kendi uyur (hızlı yeniden açılış)."}
                control={<Switch checked={stopOnClose} disabled={stopOnCloseBusy} onChange={handleToggleStopOnClose} />}
              />
              <SettingRow
                label="Enter ile Mesaj Gönder"
                hint="Açıkken Enter gönderir, Shift+Enter yeni satıra geçer."
                control={
                  <Switch
                    checked={enterToSend}
                    onChange={() => {
                      const next = !enterToSend;
                      setEnterToSend(next);
                      try { localStorage.setItem("mert_swarm_enter_send", next ? "1" : "0"); } catch { /* ignore */ }
                    }}
                  />
                }
              />
              <SettingRow
                label="Komut Paleti Kısayolu"
                hint="Herhangi bir ekranda hızlı geçiş yapmak için kullan."
                control={
                  <kbd style={{
                    padding: "4px 10px", borderRadius: 6, background: "var(--bg-hover)",
                    border: "1px solid var(--border)", fontSize: 12, fontWeight: 600,
                  }}>Ctrl + K</kbd>
                }
              />
            </Card>
          </div>
        )}

        {tab === "voice" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
            <Card
              title="Ses & Mikrofon"
              description="Sesli komut için kullanılacak mikrofonu seç ve canlı ses seviyesiyle çalıştığını doğrula."
            >
              <div style={{ display: "flex", gap: 8 }}>
                <select
                  value={selectedMic}
                  onChange={(e) => {
                    setSelectedMic(e.target.value);
                    try { localStorage.setItem("mert_swarm_mic_id", e.target.value); } catch { /* ignore */ }
                  }}
                  style={{
                    flex: 1, padding: "9px 12px", borderRadius: "var(--radius-sm)",
                    border: "1px solid var(--border)", background: "var(--bg-deep)", color: "var(--text-main)", fontSize: 13,
                  }}
                >
                  <option value="">Varsayılan Sistem Mikrofonu</option>
                  {mics.map((m, idx) => (
                    <option key={m.deviceId || idx} value={m.deviceId}>
                      {m.label || `Mikrofon ${idx + 1}`}
                    </option>
                  ))}
                </select>
                <button
                  onClick={refreshMics}
                  style={{
                    display: "flex", alignItems: "center", gap: 6, padding: "9px 14px",
                    borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
                    background: "var(--bg-hover)", color: "var(--text-main)", fontSize: 12, cursor: "pointer",
                  }}
                >
                  <RefreshCw size={13} /> Cihazları Tara
                </button>
              </div>

              <SettingRow
                label="Sesli Komut Dili"
                hint="Konuşmayı metne çevirme motorunun dinleyeceği dil."
                control={
                  <select
                    value={voiceLang}
                    onChange={(e) => {
                      setVoiceLang(e.target.value);
                      try { localStorage.setItem("mert_swarm_voice_lang", e.target.value); } catch { /* ignore */ }
                    }}
                    style={{
                      padding: "6px 10px", borderRadius: "var(--radius-sm)",
                      border: "1px solid var(--border)", background: "var(--bg-hover)", color: "var(--text-main)", fontSize: 12,
                    }}
                  >
                    <option value="tr-TR">Türkçe (tr-TR)</option>
                    <option value="en-US">English (en-US)</option>
                  </select>
                }
              />

              {/* Canlı Mikrofon Testi */}
              <div style={{
                padding: 14, borderRadius: "var(--radius-sm)", background: "var(--bg-deep)",
                border: "1px solid var(--border)", display: "flex", flexDirection: "column", gap: 10,
              }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                  <span style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, fontWeight: 600 }}>
                    <Volume2 size={15} color="var(--accent)" /> Canlı Mikrofon Testi
                  </span>
                  <button
                    onClick={micTesting ? stopMicTest : startMicTest}
                    style={{
                      display: "flex", alignItems: "center", gap: 6, padding: "6px 14px",
                      borderRadius: "var(--radius-sm)", border: "none",
                      background: micTesting ? "var(--red)" : "var(--accent)",
                      color: "#fff", fontSize: 12, fontWeight: 600, cursor: "pointer",
                    }}
                  >
                    {micTesting ? <><MicOff size={13} /> Testi Durdur</> : <><Mic size={13} /> Mikrofonu Test Et</>}
                  </button>
                </div>
                <div style={{ height: 10, borderRadius: 99, background: "var(--bg-hover)", overflow: "hidden" }}>
                  <div style={{
                    width: `${micLevel}%`, height: "100%",
                    background: micLevel > 60 ? "var(--green)" : "var(--accent)",
                    transition: "width 0.08s linear",
                  }} />
                </div>
                <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  {micTesting ? `Ses algılanıyor: %${micLevel} — çubuk oynuyorsa mikrofonun %100 çalışıyor!` : "Başlat'a basıp konuş, ses çubuğunun oynadığını gör."}
                </span>
                {micError && <span style={{ fontSize: 12, color: "var(--red)" }}>⚠ {micError}</span>}
              </div>
            </Card>
          </div>
        )}

        {tab === "appearance" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
            <Card title="Görünüm & Tipografi" description="Arayüz yazı boyutunu ve okunaklılık tercihlerini ayarla.">
              <SettingRow
                label="Yazı Boyutu"
                hint="Tüm arayüz ve sohbet balonlarında anında uygulanır."
                control={
                  <div style={{ display: "flex", gap: 6 }}>
                    {[{ v: "13", l: "Küçük" }, { v: "14", l: "Standart" }, { v: "15", l: "Büyük" }].map((o) => (
                      <button
                        key={o.v}
                        onClick={() => setFontSize(o.v)}
                        style={{
                          padding: "6px 12px", borderRadius: "var(--radius-sm)",
                          border: "1px solid var(--border)", cursor: "pointer", fontSize: 12, fontWeight: 600,
                          background: fontSize === o.v ? "var(--accent-soft)" : "var(--bg-hover)",
                          color: fontSize === o.v ? "#fff" : "var(--text-muted)",
                        }}
                      >
                        {o.l}
                      </button>
                    ))}
                  </div>
                }
              />
            </Card>
          </div>
        )}

        {tab === "autonomy" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
            <Card
              title="Tam Otonom Yerel Mod"
              description="Koordinatör ve kodcu ajanların kendi Windows bilgisayarında dosya okuma, yazma ve terminal komutu çalıştırma yetkisini yönet."
            >
              <SettingRow
                label="Tam Otonom Mod (Onaysız Çalış)"
                hint={fullAutonomy ? "Aktif: Ajanlar kullanıcı klasörlerinde onaysız çalışır." : "Kapalı: Yerel PC erişimi devre dışı."}
                control={<Switch checked={fullAutonomy} disabled={autonomyBusy} onChange={handleToggleAutonomy} />}
              />
              <div style={{
                display: "flex", alignItems: "center", gap: 8, padding: "10px 12px",
                borderRadius: "var(--radius-sm)", background: "var(--bg-deep)", border: "1px solid var(--border)",
                fontSize: 12, color: "var(--text-muted)",
              }}>
                <CheckCircle2 size={15} color="var(--green)" />
                <span>Windows çekirdek dizinleri (<code>C:\Windows</code>, <code>System32</code>) her zaman koruma altındadır.</span>
              </div>
            </Card>
          </div>
        )}

        {tab === "connection" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
            <Card
              title="Backend API Key"
              description="Auto-Wake ile pod açıldığında anahtar otomatik üretilip aktarılır. Sadece harici bir sunucuya bağlanıyorsan elle gir."
            >
              <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                <span style={{ color: "var(--text-muted)" }}>Durum:</span>
                {configured === null ? (
                  <span style={{ color: "var(--text-dim)" }}>yükleniyor…</span>
                ) : configured ? (
                  <span style={{ color: "var(--green)", fontWeight: 600 }}>● Ayarlı</span>
                ) : (
                  <span style={{ color: "var(--red)", fontWeight: 600 }}>○ Ayarlanmadı</span>
                )}
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  type="password"
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") handleSaveKey(); }}
                  placeholder="Harici backend API anahtarı…"
                  style={{
                    flex: 1, background: "var(--bg-deep)", border: "1px solid var(--border)",
                    color: "var(--text-main)", borderRadius: "var(--radius-sm)", padding: "9px 12px", fontSize: 13,
                  }}
                />
                <button
                  onClick={handleSaveKey}
                  disabled={!value.trim() || saving}
                  style={{
                    display: "flex", alignItems: "center", gap: 6, padding: "9px 16px",
                    borderRadius: "var(--radius-sm)", border: "none", background: "var(--accent)",
                    color: "#fff", fontSize: 13, fontWeight: 600, cursor: "pointer",
                    opacity: !value.trim() || saving ? 0.5 : 1,
                  }}
                >
                  <Save size={14} /> Kaydet
                </button>
              </div>
              {status && (
                <span style={{ fontSize: 12, color: status.kind === "ok" ? "var(--green)" : "var(--red)" }}>
                  {status.text}
                </span>
              )}
            </Card>
          </div>
        )}
      </div>
    </div>
  );
}
