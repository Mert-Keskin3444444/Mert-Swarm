import React, { useState } from "react";
import { MessageSquarePlus, FolderGit2, Pin, Zap, Settings, Download, FolderOpen, Lock, MessageSquare, Trash2 } from "lucide-react";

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
  { icon: FolderGit2,        label: "Projeler",     id: "projects" },
  { icon: Pin,               label: "Sabitlenmiş",  id: "pinned" },
  { icon: Zap,               label: "RunPod A40",   id: "runpod" },
  { icon: Settings,          label: "Ayarlar",      id: "settings" },
];

export default function LeftPanel({ onNav, activeId, sessions = [], activeSessionId, onSelectSession, onDeleteSession }) {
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
      <div style={{ display:"flex", alignItems:"center", gap:10, padding:"6px 10px 18px",
        borderBottom:"1px solid var(--border)", marginBottom:10, WebkitAppRegion:"drag", cursor:"grab" }}>
        <div style={{ display:"flex", alignItems:"center", justifyContent:"center",
          width:30, height:30, borderRadius:"var(--radius-sm)",
          background:"linear-gradient(135deg, var(--accent-soft), var(--accent))" }}>
          <span style={{ fontSize:16 }}>⚡</span>
        </div>
        <span style={{ fontWeight:800, fontSize:15, letterSpacing:"-0.3px" }}>Mert Swarm</span>
      </div>
      <nav style={{ display:"flex", flexDirection:"column", gap:2 }}>
        {NAV.map(({ icon: Icon, label, id, disabled }) => {
          const active = activeId === id;
          return (
            <button key={id} onClick={() => !disabled && onNav(id)} disabled={disabled}
              title={disabled ? "Yakında" : undefined} style={{
              position:"relative", display:"flex", alignItems:"center", gap:9, padding:"9px 10px",
              borderRadius:"var(--radius-sm)", border:"none",
              background: active ? "var(--bg-hover)" : "transparent",
              color: disabled ? "var(--text-dim)" : (active ? "var(--text-main)" : "var(--text-muted)"),
              cursor: disabled ? "default" : "pointer", fontSize:13, fontWeight: active ? 600 : 500,
              textAlign:"left", width:"100%", opacity: disabled ? 0.55 : 1,
              transition:"background 0.15s var(--ease), color 0.15s var(--ease)",
            }}>
              {active && <span style={{ position:"absolute", left:0, top:"20%", bottom:"20%",
                width:3, borderRadius:2, background:"var(--accent)" }} />}
              <Icon size={16} /><span style={{ flex:1 }}>{label}</span>
              {disabled && <Lock size={12} />}
            </button>
          );
        })}
      </nav>
      {sessions.length > 0 && (
        <div style={{ flex:1, overflowY:"auto", marginTop:10, paddingTop:10, borderTop:"1px solid var(--border)",
          display:"flex", flexDirection:"column", gap:3, minHeight:0 }}>
          <div style={{ fontSize:10, fontWeight:700, textTransform:"uppercase", letterSpacing:"0.6px",
            color:"var(--text-dim)", padding:"0 8px 4px" }}>
            Geçmiş Sohbetler
          </div>
          {sessions.map((s) => {
            const isCur = activeId === "new" && s.id === activeSessionId;
            return (
              <div key={s.id} style={{
                display:"flex", alignItems:"center", gap:6, padding:"6px 8px",
                borderRadius:"var(--radius-sm)", cursor:"pointer",
                background: isCur ? "var(--bg-hover)" : "transparent",
                color: isCur ? "var(--text-main)" : "var(--text-muted)", fontSize:12,
              }} onClick={() => onSelectSession?.(s.id)}>
                <MessageSquare size={13} style={{ flexShrink:0, opacity:0.75 }} />
                <span style={{ flex:1, overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap" }}>
                  {s.title}
                </span>
                {sessions.length > 1 && (
                  <button
                    onClick={(e) => { e.stopPropagation(); onDeleteSession?.(s.id); }}
                    title="Sohbeti sil"
                    style={{ border:"none", background:"transparent", color:"var(--text-dim)",
                      cursor:"pointer", padding:2, display:"flex", alignItems:"center" }}
                  >
                    <Trash2 size={12} />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
      <div style={{ display:"flex", flexDirection:"column", gap:4, marginTop:"auto" }}>
        <button onClick={handleSaveToPc} disabled={syncing} title="Projeyi yerel bir klasöre indir" style={{
          display:"flex", alignItems:"center", gap:8, padding:"8px 10px",
          borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
          background:"transparent", color:"var(--text-muted)",
          cursor: syncing ? "default" : "pointer", fontSize:13, textAlign:"left", width:"100%",
          opacity: syncing ? 0.6 : 1, transition:"background 0.15s var(--ease)",
        }}
        onMouseEnter={e => !syncing && (e.currentTarget.style.background = "var(--bg-hover)")}
        onMouseLeave={e => (e.currentTarget.style.background = "transparent")}>
          <Download size={16} /><span style={{ flex:1 }}>📥 Projeyi PC'ye Kaydet</span>
        </button>
        <button onClick={handleOpenFolder} title="Son kaydedilen yerel klasörü aç" style={{
          display:"flex", alignItems:"center", gap:8, padding:"8px 10px",
          borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
          background:"transparent", color:"var(--text-muted)",
          cursor:"pointer", fontSize:13, textAlign:"left", width:"100%",
          transition:"background 0.15s var(--ease)",
        }}
        onMouseEnter={e => (e.currentTarget.style.background = "var(--bg-hover)")}
        onMouseLeave={e => (e.currentTarget.style.background = "transparent")}>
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
        borderRadius:"var(--radius)", padding:"10px 12px",
        display:"flex", flexDirection:"column", gap:6, boxShadow:"var(--shadow-sm)" }}>
        <div style={{ display:"flex", justifyContent:"space-between", alignItems:"center" }}>
          <span style={{ fontSize:12, color:"var(--text-muted)", fontWeight:700 }}>RunPod A40</span>
          <span style={{ display:"flex", alignItems:"center", gap:4, fontSize:11, color:"var(--green)" }}>
            <span style={{ width:6, height:6, borderRadius:"50%", background:"var(--green)" }} />Çalışıyor
          </span>
        </div>
        <div style={{ display:"flex", justifyContent:"space-between" }}>
          <span style={{ fontSize:11, color:"var(--text-dim)" }}>$0.59/saat</span>
          <span style={{ fontSize:11, color:"var(--text-dim)" }}>CA-MTL-1</span>
        </div>
      </div>
    </aside>
  );
}
