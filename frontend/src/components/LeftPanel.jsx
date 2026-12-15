import React, { useState } from "react";
import { MessageSquarePlus, FolderGit2, Pin, Zap, Settings, Download, FolderOpen, Lock } from "lucide-react";

// Arayüz denetiminde bulundu: "Projeler"/"Sabitlenmiş"/"RunPod A40" tıklanınca
// App.jsx'te hiçbir ekrana bağlı değildi — "new" ile aynı sohbet ekranını
// gösteriyorlardı, sadece sol menüdeki vurgu değişiyordu. Arkasında hiçbir
// handler/API olmadan tıklanabilir görünmeleri kullanıcıyı yanıltıyordu.
// Henüz bir ekranları olmadığı için (backend tarafında da karşılığı yok)
// ModelSelector'daki "A40'ta henüz desteklenmiyor" kilidiyle aynı dürüst
// desen uygulanıyor: devre dışı + "Yakında" — sessizce hiçbir şey yapan bir
// tık yerine.
const NAV = [
  { icon: MessageSquarePlus, label: "Yeni Konu",    id: "new" },
  { icon: FolderGit2,        label: "Projeler",     id: "projects", disabled: true },
  { icon: Pin,               label: "Sabitlenmiş",  id: "pinned",   disabled: true },
  { icon: Zap,               label: "RunPod A40",   id: "runpod",   disabled: true },
  { icon: Settings,          label: "Ayarlar",      id: "settings" },
];

export default function LeftPanel({ onNav, activeId }) {
  const [syncStatus, setSyncStatus] = useState(null); // { kind: "info"|"ok"|"error", text }
  const [syncing, setSyncing] = useState(false);

  async function handleSaveToPc() {
    if (!window.swarm?.saveProjectToFolder) return;
    setSyncing(true);
    setSyncStatus({ kind: "info", text: "Klasör seçiliyor…" });
    try {
      const picked = await window.swarm.selectTargetFolder();
      if (!picked.ok) {
        setSyncStatus(picked.canceled ? null : { kind: "error", text: picked.error || "Klasör seçilemedi." });
        return;
      }
      setSyncStatus({ kind: "info", text: "Proje kaydediliyor…" });
      const result = await window.swarm.saveProjectToFolder(picked.folder);
      if (result.ok) {
        setSyncStatus({ kind: "ok", text: `✓ ${result.saved} dosya kaydedildi${result.skipped ? ` (${result.skipped} atlandı)` : ""}.` });
      } else {
        setSyncStatus({ kind: "error", text: result.error || "Kaydetme başarısız." });
      }
    } catch (e) {
      setSyncStatus({ kind: "error", text: e?.message || String(e) });
    } finally {
      setSyncing(false);
    }
  }

  async function handleOpenFolder() {
    if (!window.swarm?.openTargetFolder) return;
    const result = await window.swarm.openTargetFolder();
    if (!result.ok) setSyncStatus({ kind: "error", text: result.error || "Klasör açılamadı." });
  }

  return (
    <aside style={{ width:220, minWidth:220, background:"var(--bg-panel)",
      borderRight:"1px solid var(--border)", display:"flex", flexDirection:"column",
      padding:"12px 8px", gap:4, userSelect:"none" }}>
      <div style={{ display:"flex", alignItems:"center", gap:8, padding:"8px 10px 16px",
        borderBottom:"1px solid var(--border)", marginBottom:8 }}>
        <span style={{ fontSize:20 }}>⚡</span>
        <span style={{ fontWeight:700, fontSize:15, letterSpacing:"-0.3px" }}>Mert Swarm</span>
      </div>
      <nav style={{ display:"flex", flexDirection:"column", gap:2, flex:1 }}>
        {NAV.map(({ icon: Icon, label, id, disabled }) => (
          <button key={id} onClick={() => !disabled && onNav(id)} disabled={disabled}
            title={disabled ? "Yakında" : undefined} style={{
            display:"flex", alignItems:"center", gap:8, padding:"8px 10px",
            borderRadius:"var(--radius-sm)", border:"none",
            background: activeId === id ? "var(--bg-hover)" : "transparent",
            color: disabled ? "var(--text-dim)" : (activeId === id ? "var(--text-main)" : "var(--text-muted)"),
            cursor: disabled ? "default" : "pointer", fontSize:13, textAlign:"left", width:"100%",
            opacity: disabled ? 0.55 : 1,
          }}>
            <Icon size={16} /><span style={{ flex:1 }}>{label}</span>
            {disabled && <Lock size={12} />}
          </button>
        ))}
      </nav>
      <div style={{ display:"flex", flexDirection:"column", gap:4, marginTop:"auto" }}>
        <button onClick={handleSaveToPc} disabled={syncing} title="Projeyi yerel bir klasöre indir" style={{
          display:"flex", alignItems:"center", gap:8, padding:"8px 10px",
          borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
          background:"transparent", color:"var(--text-muted)",
          cursor: syncing ? "default" : "pointer", fontSize:13, textAlign:"left", width:"100%",
          opacity: syncing ? 0.6 : 1,
        }}>
          <Download size={16} /><span style={{ flex:1 }}>📥 Projeyi PC'ye Kaydet</span>
        </button>
        <button onClick={handleOpenFolder} title="Son kaydedilen yerel klasörü aç" style={{
          display:"flex", alignItems:"center", gap:8, padding:"8px 10px",
          borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
          background:"transparent", color:"var(--text-muted)",
          cursor:"pointer", fontSize:13, textAlign:"left", width:"100%",
        }}>
          <FolderOpen size={16} /><span style={{ flex:1 }}>📂 Klasörü Aç</span>
        </button>
        {syncStatus && (
          <div style={{ fontSize:11, padding:"2px 2px",
            color: syncStatus.kind === "error" ? "var(--red, #e5484d)"
                 : syncStatus.kind === "ok" ? "var(--green)" : "var(--text-dim)" }}>
            {syncStatus.text}
          </div>
        )}
      </div>
      <div style={{ background:"var(--bg-deep)", border:"1px solid var(--border)",
        borderRadius:"var(--radius-sm)", padding:"8px 10px",
        display:"flex", flexDirection:"column", gap:4 }}>
        <div style={{ display:"flex", justifyContent:"space-between" }}>
          <span style={{ fontSize:12, color:"var(--text-muted)", fontWeight:600 }}>RunPod A40</span>
          <span style={{ fontSize:11, color:"var(--green)" }}>● Çalışıyor</span>
        </div>
        <div style={{ display:"flex", justifyContent:"space-between" }}>
          <span style={{ fontSize:11, color:"var(--text-dim)" }}>$0.59/saat</span>
          <span style={{ fontSize:11, color:"var(--text-dim)" }}>CA-MTL-1</span>
        </div>
      </div>
    </aside>
  );
}
