import React from "react";
import { MessageSquarePlus, FolderGit2, Pin, Zap, Settings } from "lucide-react";

const NAV = [
  { icon: MessageSquarePlus, label: "Yeni Konu",    id: "new" },
  { icon: FolderGit2,        label: "Projeler",     id: "projects" },
  { icon: Pin,               label: "Sabitlenmiş",  id: "pinned" },
  { icon: Zap,               label: "RunPod A40",   id: "runpod" },
  { icon: Settings,          label: "Ayarlar",      id: "settings" },
];

export default function LeftPanel({ onNav, activeId }) {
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
        {NAV.map(({ icon: Icon, label, id }) => (
          <button key={id} onClick={() => onNav(id)} style={{
            display:"flex", alignItems:"center", gap:8, padding:"8px 10px",
            borderRadius:"var(--radius-sm)", border:"none",
            background: activeId === id ? "var(--bg-hover)" : "transparent",
            color: activeId === id ? "var(--text-main)" : "var(--text-muted)",
            cursor:"pointer", fontSize:13, textAlign:"left", width:"100%",
          }}>
            <Icon size={16} /><span style={{ flex:1 }}>{label}</span>
          </button>
        ))}
      </nav>
      <div style={{ background:"var(--bg-deep)", border:"1px solid var(--border)",
        borderRadius:"var(--radius-sm)", padding:"8px 10px", marginTop:"auto",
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
