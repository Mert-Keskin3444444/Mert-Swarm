import React, { useState } from "react";
import { Pin, Plus, Trash2, Send } from "lucide-react";

const DEFAULT_PINS = [
  { id: "pin-1", title: "Tam Otonom PC Kontrolü", text: "Masaüstü klasörümdeki dosyaları listele ve bana özet ver." },
  { id: "pin-2", title: "Self-Heal Kalite Tarama", text: "Backend testlerini çalıştır, hata varsa kendin düzeltip doğrula." },
];

export default function PinnedPanel({ onLaunchPrompt }) {
  const [pins, setPins] = useState(() => {
    try {
      const saved = localStorage.getItem("mert_swarm_pins");
      if (saved) return JSON.parse(saved);
    } catch { /* ignore */ }
    return DEFAULT_PINS;
  });
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");

  function persist(next) {
    setPins(next);
    try { localStorage.setItem("mert_swarm_pins", JSON.stringify(next)); } catch { /* ignore */ }
  }

  function addPin(e) {
    e.preventDefault();
    if (!text.trim()) return;
    persist([{ id: `pin-${Date.now()}`, title: title.trim() || "Sabit Prompt", text: text.trim() }, ...pins]);
    setTitle("");
    setText("");
  }

  function removePin(id) {
    persist(pins.filter((p) => p.id !== id));
  }

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "28px 32px", maxWidth: 860, width: "100%", margin: "0 auto" }}>
      <div style={{ marginBottom: 24 }}>
        <h1 style={{ fontSize: 22, fontWeight: 700, letterSpacing: "-0.4px", marginBottom: 4 }}>Sabitlenmiş</h1>
        <p style={{ fontSize: 13, color: "var(--text-muted)" }}>Sık kullandığın promptları ve komutları burada sakla, tek tıkla ajanlara gönder.</p>
      </div>

      <form onSubmit={addPin} style={{
        display: "flex", flexDirection: "column", gap: 10, padding: 16, marginBottom: 24,
        background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)",
      }}>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Başlık (ör. Günlük Bakım)"
          style={{
            padding: "8px 12px", borderRadius: "var(--radius-sm)",
            border: "1px solid var(--border)", background: "var(--bg-deep)", color: "var(--text-main)", fontSize: 13,
          }}
        />
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={2}
          placeholder="Sabitlenecek prompt veya talimat..."
          style={{
            padding: "8px 12px", borderRadius: "var(--radius-sm)", resize: "vertical",
            border: "1px solid var(--border)", background: "var(--bg-deep)", color: "var(--text-main)", fontSize: 13,
          }}
        />
        <button type="submit" style={{
          alignSelf: "flex-end", display: "flex", alignItems: "center", gap: 6, padding: "8px 16px",
          borderRadius: "var(--radius-sm)", border: "none", background: "var(--accent)",
          color: "#fff", fontSize: 13, fontWeight: 600, cursor: "pointer",
        }}>
          <Plus size={15} /> Sabitle
        </button>
      </form>

      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {pins.map((pin) => (
          <div key={pin.id} style={{
            background: "var(--bg-card)", border: "1px solid var(--border)",
            borderRadius: "var(--radius)", padding: 16, display: "flex", alignItems: "flex-start", gap: 12,
          }}>
            <Pin size={16} color="var(--accent)" style={{ marginTop: 2, flexShrink: 0 }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>{pin.title}</div>
              <div style={{ fontSize: 13, color: "var(--text-muted)", lineHeight: 1.5 }}>{pin.text}</div>
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              <button
                onClick={() => onLaunchPrompt(pin.text)}
                title="Sohbete gönder"
                style={{
                  display: "flex", alignItems: "center", gap: 5, padding: "6px 12px",
                  borderRadius: "var(--radius-sm)", border: "none", background: "var(--accent-soft)",
                  color: "var(--accent)", fontSize: 12, fontWeight: 600, cursor: "pointer",
                }}
              >
                <Send size={13} /> Gönder
              </button>
              <button
                onClick={() => removePin(pin.id)}
                title="Sil"
                style={{
                  padding: "6px 8px", borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
                  background: "transparent", color: "var(--text-dim)", cursor: "pointer",
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
