import React from "react";

const GROUPS = [
  { key:"working", label:"Çalışıyor",       dot:"var(--green)"  },
  { key:"review",  label:"İncelemeye hazır", dot:"var(--yellow)" },
  { key:"waiting", label:"Sizi bekleyenler", dot:"var(--accent)" },
  { key:"idle",    label:"Boşta",            dot:"var(--text-dim)" },
];

export default function RightPanel({ agentStatus }) {
  return (
    <aside style={{ width:240, minWidth:240, background:"var(--bg-panel)",
      borderLeft:"1px solid var(--border)", display:"flex", flexDirection:"column",
      padding:"12px 10px", gap:12, overflowY:"auto" }}>
      <div style={{ display:"flex", justifyContent:"space-between", paddingBottom:8,
        borderBottom:"1px solid var(--border)" }}>
        <span style={{ fontWeight:700, fontSize:13 }}>12 Ajan</span>
        <span style={{ fontSize:11, color:"var(--text-dim)" }}>Canlı Takip</span>
      </div>
      {GROUPS.map(({ key, label, dot }) => {
        const agents = agentStatus[key] || [];
        return (
          <div key={key} style={{ display:"flex", flexDirection:"column", gap:4 }}>
            <div style={{ display:"flex", alignItems:"center", gap:6, marginBottom:2 }}>
              <span style={{ width:7, height:7, borderRadius:"50%", background:dot, flexShrink:0 }}/>
              <span style={{ fontSize:11, color:"var(--text-muted)", fontWeight:600, flex:1,
                textTransform:"uppercase", letterSpacing:"0.5px" }}>{label}</span>
              <span style={{ fontSize:11, color:"var(--text-dim)", background:"var(--bg-hover)",
                borderRadius:10, padding:"0 6px" }}>{agents.length}</span>
            </div>
            {agents.length === 0
              ? <div style={{ fontSize:11, color:"var(--text-dim)", paddingLeft:14 }}>—</div>
              : agents.map(a => (
                <div key={a.role} style={{ background:"var(--bg-hover)", borderRadius:"var(--radius-sm)",
                  padding:"5px 8px", display:"flex", flexDirection:"column", gap:2 }}>
                  <div style={{ fontSize:12, fontWeight:500 }}>{a.display_name}</div>
                  {a.task && <div style={{ fontSize:11, color:"var(--text-muted)",
                    fontFamily:"var(--font-mono)" }} title={a.task}>
                    {a.task.length > 32 ? a.task.slice(0,32)+"…" : a.task}
                  </div>}
                  {a.sandboxed && (
                    <div style={{ display:"flex", alignItems:"center", gap:4, marginTop:1 }}
                      title={a.worktree_root ? `Sandbox kökü: ${a.worktree_root}` : "Sandbox kökü henüz atanmadı"}>
                      <span style={{ fontSize:10, color:"var(--green)" }}>🔒</span>
                      <span style={{ fontSize:10, color:"var(--text-dim)", fontFamily:"var(--font-mono)",
                        overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap" }}>
                        {a.worktree_root || "sandbox atanmadı"}
                      </span>
                    </div>
                  )}
                </div>
              ))
            }
          </div>
        );
      })}
    </aside>
  );
}
