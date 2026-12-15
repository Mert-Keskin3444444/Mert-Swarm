import React from "react";

const GROUPS = [
  { key:"working", label:"Çalışıyor",       dot:"var(--green)"  },
  { key:"review",  label:"İncelemeye hazır", dot:"var(--yellow)" },
  { key:"waiting", label:"Sizi bekleyenler", dot:"var(--accent)" },
  { key:"idle",    label:"Boşta",            dot:"var(--text-dim)" },
];

export default function RightPanel({ agentStatus }) {
  return (
    <aside style={{ width:250, minWidth:250, background:"var(--bg-panel)",
      borderLeft:"1px solid var(--border)", display:"flex", flexDirection:"column",
      padding:"14px 12px", gap:14, overflowY:"auto" }}>
      <div style={{ display:"flex", justifyContent:"space-between", alignItems:"center", paddingBottom:10,
        borderBottom:"1px solid var(--border)" }}>
        <span style={{ fontWeight:800, fontSize:14, letterSpacing:"-0.2px" }}>12 Ajan</span>
        <span style={{ fontSize:10, color:"var(--text-dim)", background:"var(--bg-hover)",
          padding:"2px 8px", borderRadius:10, fontWeight:600, letterSpacing:"0.3px" }}>CANLI</span>
      </div>
      {GROUPS.map(({ key, label, dot }) => {
        const agents = agentStatus[key] || [];
        return (
          <div key={key} style={{ display:"flex", flexDirection:"column", gap:5 }}>
            <div style={{ display:"flex", alignItems:"center", gap:6, marginBottom:1 }}>
              <span style={{ width:7, height:7, borderRadius:"50%", background:dot, flexShrink:0,
                boxShadow:`0 0 6px ${dot}` }}/>
              <span style={{ fontSize:11, color:"var(--text-muted)", fontWeight:700, flex:1,
                textTransform:"uppercase", letterSpacing:"0.5px" }}>{label}</span>
              <span style={{ fontSize:11, color:"var(--text-dim)", background:"var(--bg-hover)",
                borderRadius:10, padding:"0 7px", fontWeight:600 }}>{agents.length}</span>
            </div>
            {agents.length === 0
              ? <div style={{ fontSize:11, color:"var(--text-dim)", paddingLeft:14 }}>—</div>
              : agents.map(a => (
                <div key={a.role} style={{ background:"var(--bg-hover)", borderRadius:"var(--radius-sm)",
                  padding:"7px 10px", display:"flex", flexDirection:"column", gap:3,
                  border:"1px solid transparent", transition:"border-color 0.15s var(--ease)" }}>
                  <div style={{ fontSize:12, fontWeight:600 }}>{a.display_name}</div>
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
