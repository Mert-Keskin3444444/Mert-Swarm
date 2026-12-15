import React, { useEffect, useState } from "react";
import { Search, MessageSquarePlus, FolderGit2, Pin, Zap, Settings, Sparkles } from "lucide-react";

export default function CommandPalette({ open, onClose, onAction }) {
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (open) setQuery("");
  }, [open]);

  if (!open) return null;

  const commands = [
    { id: "new",      icon: MessageSquarePlus, label: "Yeni Sohbet Başlat",         hint: "Sohbeti sıfırla" },
    { id: "projects", icon: FolderGit2,        label: "Projeler & Değişen Dosyalar", hint: "Çalışma alanları" },
    { id: "pinned",   icon: Pin,               label: "Sabitlenmiş Promptlar",      hint: "Hızlı komutlar" },
    { id: "runpod",   icon: Zap,               label: "RunPod A40 & Evrim Paneli",  hint: "GPU & Faz 5" },
    { id: "settings", icon: Settings,          label: "Ayarlar",                    hint: "API & Tercihler" },
    { id: "audit",    icon: Sparkles,          label: "Otonom Öz-Denetim (Faz 5)",  hint: "RunPod A40 sekmesine git" },
  ];

  const filtered = commands.filter((c) =>
    `${c.label} ${c.hint}`.toLowerCase().includes(query.trim().toLowerCase())
  );

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed", inset: 0, zIndex: 9999,
        background: "rgba(0, 0, 0, 0.6)", backdropFilter: "blur(4px)",
        display: "flex", alignItems: "flex-start", justifyContent: "center", paddingTop: "14vh",
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: "100%", maxWidth: 480, background: "var(--bg-card)",
          border: "1px solid var(--border)", borderRadius: "var(--radius-lg)",
          boxShadow: "var(--shadow-md)", overflow: "hidden",
        }}
      >
        <div style={{
          display: "flex", alignItems: "center", gap: 10, padding: "12px 16px",
          borderBottom: "1px solid var(--border)",
        }}>
          <Search size={16} color="var(--text-muted)" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "Enter" && filtered[0]) {
                onAction(filtered[0].id);
                onClose();
              }
            }}
            placeholder="Komut veya sekme ara... (ESC ile kapat)"
            style={{
              flex: 1, border: "none", background: "transparent",
              color: "var(--text-main)", fontSize: 14, outline: "none", boxShadow: "none",
            }}
          />
          <kbd style={{
            fontSize: 10, padding: "2px 6px", borderRadius: 4,
            background: "var(--bg-hover)", color: "var(--text-dim)", border: "1px solid var(--border)",
          }}>ESC</kbd>
        </div>

        <div style={{ padding: 6, display: "flex", flexDirection: "column", gap: 2, maxHeight: 320, overflowY: "auto" }}>
          {filtered.length === 0 ? (
            <div style={{ padding: 16, textAlign: "center", fontSize: 12, color: "var(--text-dim)" }}>
              Eşleşen komut bulunamadı.
            </div>
          ) : (
            filtered.map(({ id, icon: Icon, label, hint }) => (
              <button
                key={id}
                onClick={() => { onAction(id); onClose(); }}
                style={{
                  display: "flex", alignItems: "center", gap: 10, padding: "10px 12px",
                  borderRadius: "var(--radius-sm)", border: "none", background: "transparent",
                  color: "var(--text-main)", cursor: "pointer", textAlign: "left", width: "100%",
                }}
                onMouseEnter={(e) => (e.currentTarget.style.background = "var(--bg-hover)")}
                onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
              >
                <Icon size={15} color="var(--accent)" />
                <span style={{ flex: 1, fontSize: 13, fontWeight: 500 }}>{label}</span>
                <span style={{ fontSize: 11, color: "var(--text-dim)" }}>{hint}</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
