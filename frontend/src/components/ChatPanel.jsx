import React, { useEffect, useRef, useState } from "react";
import { Send, Bot, User } from "lucide-react";
import ModelSelector from "./ModelSelector";
import MarkdownMessage from "./MarkdownMessage";

// backend/agents/roles.py'deki AgentRole enum'u ile birebir eşleşmeli —
// arayüz denetiminde bulundu: burada sadece 7 rol vardı, 12 ajandan 5'i
// (Y1, Y2, KK, PR&Merge, Hata Ayıklayıcı) hiç seçilemiyordu — sağ paneldeki
// "12 Ajan" etiketi doğruydu ama sohbetten bu 5 role doğrudan mesaj
// gönderilemiyordu.
const ROLES = [
  { value:"koordinator",      label:"Koordinatör"            },
  { value:"genel_mudur",      label:"Genel Müdür"            },
  { value:"yonetici_1",       label:"Y1 Hız ve Altyapı"      },
  { value:"yonetici_2",       label:"Y2 Mimari Kalite"       },
  { value:"h1",               label:"H1 Backend"             },
  { value:"h2",               label:"H2 Frontend"            },
  { value:"h3",               label:"H3 RunPod"              },
  { value:"h4",               label:"H4 Test/CI"             },
  { value:"kalite_kontrol",   label:"Kalite Kontrol"         },
  { value:"pr_merge",         label:"PR ve Merge Yöneticisi" },
  { value:"hata_ayiklayici",  label:"Hata Ayıklayıcı"        },
  { value:"arastirmaci",      label:"Araştırmacı"            },
];

function MessageContent({ content }) {
  const parts = content.split(/(```[\s\S]*?```)/g);
  return parts.map((part, i) => {
    if (part.startsWith("```")) {
      const lines = part.slice(3,-3).split("\n");
      const lang = lines[0].trim();
      const code = lines.slice(1).join("\n");
      return <div key={i}>{lang && <span style={{ fontSize:10, color:"var(--text-dim)",
        background:"var(--bg-hover)", padding:"1px 6px", borderRadius:"2px 2px 0 0" }}>{lang}</span>}
        <pre style={{ marginTop:0 }}>{code}</pre></div>;
    }
    return <span key={i} style={{ whiteSpace:"pre-wrap", wordBreak:"break-word" }}>{part}</span>;
  });
}

export default function ChatPanel({ onSend, streamBuffer, streaming, connected, lastError }) {
  const [messages, setMessages] = useState([
    { role:"assistant", content:"Merhaba! Ben Mert Swarm koordinatörüyüm. Ne yapmamı istiyorsun?", agent:"Koordinatör" }
  ]);
  const [input, setInput] = useState("");
  const [role,  setRole]  = useState("koordinator");
  const bottomRef  = useRef(null);
  const prevStream = useRef(false);

  useEffect(() => {
    if (!streaming && prevStream.current && streamBuffer) {
      const r = ROLES.find(r => r.value === role);
      setMessages(p => [...p, { role:"assistant", content:streamBuffer, agent:r?.label || role }]);
    }
    prevStream.current = streaming;
  }, [streaming, streamBuffer, role]);

  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior:"smooth" }); }, [messages, streamBuffer]);

  const send = () => {
    if (!input.trim() || !connected) return;
    setMessages(p => [...p, { role:"user", content:input }]);
    onSend(role, input);
    setInput("");
  };

  return (
    <div style={{ flex:1, display:"flex", flexDirection:"column", overflow:"hidden", background:"var(--bg-deep)" }}>
      {/* Mesajlar */}
      <div style={{ flex:1, overflowY:"auto", padding:"22px 26px", display:"flex", flexDirection:"column", gap:18 }}>
        {messages.map((m, i) => (
          <div key={i} style={{ maxWidth:"78%", display:"flex", flexDirection:"column", gap:5,
            alignSelf: m.role==="user" ? "flex-end" : "flex-start",
            alignItems: m.role==="user" ? "flex-end" : "flex-start" }}>
            <div style={{ display:"flex", alignItems:"center", gap:5, fontSize:11, color:"var(--text-dim)", fontWeight:600 }}>
              {m.role==="user" ? <><User size={12}/> Sen</> : <><Bot size={12}/> {m.agent}</>}
            </div>
            <div style={{
              background: m.role==="user" ? "var(--accent-soft)" : "var(--bg-panel)",
              border: m.role==="user" ? "none" : "1px solid var(--border)",
              borderRadius:"var(--radius-lg)",
              borderBottomRightRadius: m.role==="user" ? 4 : "var(--radius-lg)",
              borderBottomLeftRadius: m.role==="user" ? "var(--radius-lg)" : 4,
              padding:"11px 15px", fontSize:13, lineHeight:1.6, boxShadow:"var(--shadow-sm)",
              color: m.role==="user" ? "#fff" : "var(--text-main)" }}>
              <MarkdownMessage content={m.content}/>
            </div>
          </div>
        ))}
        {streaming && streamBuffer && (
          <div style={{ maxWidth:"78%", display:"flex", flexDirection:"column", gap:5, alignSelf:"flex-start" }}>
            <div style={{ display:"flex", alignItems:"center", gap:5, fontSize:11, color:"var(--text-dim)", fontWeight:600 }}>
              <Bot size={12}/> {ROLES.find(r=>r.value===role)?.label}
            </div>
            <div style={{ background:"var(--bg-panel)", border:"1px solid var(--border)",
              borderRadius:"var(--radius-lg)", borderBottomLeftRadius:4,
              padding:"11px 15px", fontSize:13, boxShadow:"var(--shadow-sm)" }}>
              <MarkdownMessage content={streamBuffer}/><span style={{ opacity:0.6 }}>▌</span>
            </div>
          </div>
        )}
        <div ref={bottomRef}/>
      </div>

      {/* Input */}
      <div style={{ borderTop:"1px solid var(--border)", padding:"14px 18px", display:"flex",
        gap:10, alignItems:"flex-end", background:"var(--bg-panel)" }}>
        <select value={role} onChange={e=>setRole(e.target.value)} style={{
          background:"var(--bg-hover)", border:"1px solid var(--border)", color:"var(--text-muted)",
          borderRadius:"var(--radius-sm)", padding:"8px 10px", fontSize:12, outline:"none",
          cursor:"pointer", minWidth:110, alignSelf:"flex-end", marginBottom:2 }}>
          {ROLES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
        </select>
        <textarea value={input} onChange={e=>setInput(e.target.value)}
          onKeyDown={e=>{ if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send();} }}
          placeholder={connected?"Mesaj yaz…":"Bağlantı bekleniyor…"}
          rows={3} disabled={!connected||streaming}
          style={{ flex:1, background:"var(--bg-hover)", border:"1px solid var(--border)",
            color:"var(--text-main)", borderRadius:"var(--radius)", padding:"11px 14px",
            fontSize:13, fontFamily:"var(--font-ui)", resize:"none", outline:"none", lineHeight:1.5,
            transition:"border-color 0.15s var(--ease)" }}/>
        <button onClick={send} disabled={!input.trim()||!connected||streaming}
          style={{ background:"var(--accent-soft)", border:"none", color:"#fff",
            borderRadius:"50%", width:40, height:40, cursor:"pointer",
            display:"flex", alignItems:"center", justifyContent:"center", alignSelf:"flex-end",
            opacity:(!input.trim()||!connected||streaming)?0.4:1, boxShadow:"var(--shadow-sm)",
            transition:"opacity 0.15s var(--ease)" }}>
          <Send size={16}/>
        </button>
      </div>

      {/* Model Seçici — sohbet kutusunun hemen altında */}
      <ModelSelector />

      {/* Durum çubuğu */}
      <div style={{ padding:"4px 16px", display:"flex", gap:12, background:"var(--bg-deep)",
        borderTop:"1px solid var(--border)", minHeight:24 }}>
        <span style={{ fontSize:11, color:connected?"var(--green)":"var(--red)" }}>
          {connected?"● Bağlı":"○ Bağlantı yok"}
        </span>
        {streaming && <span style={{ fontSize:11, color:"var(--accent)" }}>⟳ Yanıt üretiliyor…</span>}
        {!streaming && lastError && (
          <span style={{ fontSize:11, color:"var(--red)" }}>⚠ {lastError}</span>
        )}
      </div>
    </div>
  );
}
