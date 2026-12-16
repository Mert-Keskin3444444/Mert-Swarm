import React, { useEffect, useRef, useState } from "react";
import { Send, Bot, User, Mic, MicOff, FileDown, Copy, Check, Pin, RotateCcw, Paperclip, X, Zap } from "lucide-react";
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

export default function ChatPanel({ messages: propMessages, onMessagesChange, sessionTitle, onSend, streamBuffer, streaming, connected, lastError }) {
  const [localMessages, setLocalMessages] = useState([
    { role:"assistant", content:"Merhaba! Ben Mert Swarm koordinatörüyüm. Ne yapmamı istiyorsun?", agent:"Koordinatör" }
  ]);
  const messages = propMessages || localMessages;
  const setMessages = onMessagesChange || setLocalMessages;

  const [input, setInput] = useState("");
  const [role,  setRole]  = useState("koordinator");
  const [swarmMode, setSwarmMode] = useState(false);
  const [attachments, setAttachments] = useState([]); // [{ name, content }]
  const [dragOver, setDragOver] = useState(false);
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  const [copiedIdx, setCopiedIdx] = useState(-1);
  const [pinnedIdx, setPinnedIdx] = useState(-1);
  const bottomRef  = useRef(null);
  const prevStream = useRef(false);
  const recorderRef = useRef(null);
  const chunksRef   = useRef([]);
  const fileRef     = useRef(null);

  async function addFiles(fileList) {
    const items = [];
    for (const file of Array.from(fileList || []).slice(0, 5)) {
      if (file.size > 65000) continue;
      try {
        const text = await file.text();
        items.push({ name: file.name, content: text });
      } catch { /* ignore */ }
    }
    if (items.length) setAttachments((prev) => [...prev, ...items].slice(0, 5));
  }

  function copyMsg(idx, text) {
    navigator.clipboard?.writeText(text).then(() => {
      setCopiedIdx(idx);
      setTimeout(() => setCopiedIdx(-1), 1600);
    }).catch(() => {});
  }

  function pinMsg(idx, text) {
    try {
      const raw = localStorage.getItem("mert_swarm_pins");
      const existing = raw ? JSON.parse(raw) : [];
      const next = [{ id: `pin-${Date.now()}`, title: text.slice(0, 32).trim() || "Sabit Not", text }, ...existing];
      localStorage.setItem("mert_swarm_pins", JSON.stringify(next.slice(0, 40)));
      setPinnedIdx(idx);
      setTimeout(() => setPinnedIdx(-1), 1600);
    } catch { /* ignore */ }
  }

  function retryLast(idx) {
    if (!connected || streaming) return;
    for (let j = idx - 1; j >= 0; j--) {
      if (messages[j]?.role === "user") {
        onSend(role, messages[j].content);
        break;
      }
    }
  }

  const hasMediaRecorder = typeof window !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);

  async function toggleVoice() {
    setVoiceError("");
    if (!hasMediaRecorder) {
      setVoiceError("Mikrofon kaydı desteklenmiyor — Windows'ta Win + H ile sesli yazabilirsin.");
      return;
    }
    if (listening && recorderRef.current) {
      recorderRef.current.stop();
      setListening(false);
      return;
    }
    try {
      const micId = localStorage.getItem("mert_swarm_mic_id") || "";
      const constraints = micId ? { audio: { deviceId: { exact: micId } } } : { audio: true };
      const stream = await navigator.mediaDevices.getUserMedia(constraints);
      chunksRef.current = [];
      const mr = new MediaRecorder(stream);
      mr.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data); };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunksRef.current, { type: "audio/webm" });
        if (blob.size < 500) return;
        setTranscribing(true);
        try {
          const key = new URLSearchParams(window.location.search).get("api_key") || localStorage.getItem("mert_swarm_api_key") || "";
          const lang = (localStorage.getItem("mert_swarm_voice_lang") || "tr-TR").slice(0, 2);
          const fd = new FormData();
          fd.append("audio", blob, "voice.webm");
          const res = await fetch(`/api/stt?lang=${encodeURIComponent(lang)}`, {
            method: "POST",
            headers: key ? { "x-api-key": key } : {},
            body: fd,
          });
          const data = await res.json();
          if (data.ok && data.text) {
            setInput((prev) => (prev ? `${prev} ${data.text}` : data.text));
          } else {
            setVoiceError(data.error || "Ses metne çevrilemedi (Win + H ile anında sesli yazabilirsin).");
          }
        } catch {
          setVoiceError("Ses sunucuya gönderilemedi (Win + H ile anında sesli yazabilirsin).");
        } finally {
          setTranscribing(false);
        }
      };
      recorderRef.current = mr;
      mr.start();
      setListening(true);
    } catch {
      setListening(false);
      setVoiceError("Mikrofon izni verilmedi veya cihaz seçilemedi — Ayarlar > Ses & Mikrofon'dan test et.");
    }
  }

  function exportMarkdown() {
    const md = messages.map((m) => `### ${m.role === "user" ? "Sen" : (m.agent || "Ajan")}\n\n${m.content}\n`).join("\n---\n\n");
    const blob = new Blob([`# ${sessionTitle || "Mert Swarm Sohbeti"}\n\n${md}`], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `mert-swarm-${Date.now()}.md`;
    a.click();
    URL.revokeObjectURL(url);
  }

  useEffect(() => {
    if (!streaming && prevStream.current && streamBuffer) {
      const r = ROLES.find(r => r.value === role);
      setMessages(p => [...p, { role:"assistant", content:streamBuffer, agent:r?.label || role }]);
    }
    prevStream.current = streaming;
  }, [streaming, streamBuffer, role]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: streaming ? "auto" : "smooth" });
  }, [messages, streamBuffer, streaming]);

  const send = () => {
    if ((!input.trim() && attachments.length === 0) || !connected) return;
    let displayMsg = input.trim();
    let payloadMsg = displayMsg;
    if (attachments.length > 0) {
      const filesBlock = attachments
        .map((a) => `\n\n[DOSYA: ${a.name}]\n\`\`\`\n${a.content}\n\`\`\``)
        .join("");
      displayMsg = (displayMsg || "Ekli dosyaları incele:") + `\n📎 ${attachments.map((a) => a.name).join(", ")}`;
      payloadMsg = (payloadMsg || "Ekli dosyaları incele:") + filesBlock;
    }
    if (swarmMode) {
      payloadMsg = `[EKİP MODU AKTİF: Görevi planla, ilgili kodculara dağıt, test et ve kanıtlı raporla]\n\n${payloadMsg}`;
    }
    setMessages(p => [...p, { role:"user", content: displayMsg }]);
    onSend(role, payloadMsg);
    setInput("");
    setAttachments([]);
  };

  return (
    <div style={{ flex:1, display:"flex", flexDirection:"column", overflow:"hidden", background:"var(--bg-deep)" }}>
      {/* Üst Başlık & Rapor İndir (sürüklenebilir pencere çubuğu) */}
      <div style={{
        display:"flex", alignItems:"center", justifyContent:"space-between",
        padding:"10px 22px", borderBottom:"1px solid var(--border)", background:"var(--bg-panel)",
        WebkitAppRegion:"drag",
      }}>
        <span style={{ fontSize:13, fontWeight:600, color:"var(--text-main)", overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap" }}>
          {sessionTitle || "Yeni Sohbet"}
        </span>
        <button
          onClick={exportMarkdown}
          title="Sohbeti Markdown (.md) raporu olarak indir"
          style={{
            display:"flex", alignItems:"center", gap:6, padding:"5px 10px",
            borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
            background:"var(--bg-card)", color:"var(--text-muted)", fontSize:11, cursor:"pointer",
            WebkitAppRegion:"no-drag",
          }}
        >
          <FileDown size={13} /> Rapor İndir (.md)
        </button>
      </div>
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
            {m.role === "assistant" && (
              <div style={{ display:"flex", alignItems:"center", gap:6, marginTop:2 }}>
                <button onClick={() => copyMsg(i, m.content)} title="Yanıtı kopyala" style={{
                  display:"flex", alignItems:"center", gap:4, border:"none", background:"transparent",
                  color: copiedIdx === i ? "var(--green)" : "var(--text-dim)", fontSize:11, cursor:"pointer", padding:"2px 5px",
                }}>
                  {copiedIdx === i ? <><Check size={11}/> Kopyalandı</> : <><Copy size={11}/> Kopyala</>}
                </button>
                <button onClick={() => pinMsg(i, m.content)} title="Sabitlenmiş sekmesine ekle" style={{
                  display:"flex", alignItems:"center", gap:4, border:"none", background:"transparent",
                  color: pinnedIdx === i ? "var(--accent)" : "var(--text-dim)", fontSize:11, cursor:"pointer", padding:"2px 5px",
                }}>
                  <Pin size={11}/> {pinnedIdx === i ? "Sabitlendi" : "Sabitle"}
                </button>
                {i > 0 && (
                  <button onClick={() => retryLast(i)} disabled={!connected||streaming} title="Yeniden üret" style={{
                    display:"flex", alignItems:"center", gap:4, border:"none", background:"transparent",
                    color:"var(--text-dim)", fontSize:11, cursor: (!connected||streaming) ? "default" : "pointer", padding:"2px 5px",
                  }}>
                    <RotateCcw size={11}/> Yeniden
                  </button>
                )}
              </div>
            )}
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

      {/* Canlı Mikrofon Durum Çubuğu */}
      {(listening || transcribing || voiceError) && (
        <div style={{
          display:"flex", alignItems:"center", justifyContent:"space-between",
          padding:"6px 18px",
          background: listening ? "rgba(239, 68, 68, 0.14)" : transcribing ? "rgba(99, 102, 241, 0.16)" : "rgba(245, 158, 11, 0.14)",
          borderTop:"1px solid var(--border)", fontSize:12,
          color: listening ? "var(--red)" : transcribing ? "var(--accent)" : "var(--yellow)",
        }}>
          <span>
            {listening
              ? "🎙️ Kaydediliyor… Konuşabilirsin (bitirip yazıya çevirmek için mikrofona tekrar bas)"
              : transcribing
                ? "✨ Ses metne çevriliyor…"
                : `⚠ ${voiceError}`}
          </span>
          {voiceError && (
            <button onClick={() => setVoiceError("")} style={{
              border:"none", background:"transparent", color:"inherit", cursor:"pointer", fontSize:11,
            }}>Kapat</button>
          )}
        </div>
      )}

      {/* Ekli Dosyalar */}
      {attachments.length > 0 && (
        <div style={{ display:"flex", flexWrap:"wrap", gap:6, padding:"8px 18px 0", background:"var(--bg-panel)", borderTop:"1px solid var(--border)" }}>
          {attachments.map((a, idx) => (
            <span key={idx} style={{
              display:"inline-flex", alignItems:"center", gap:6, padding:"4px 8px",
              borderRadius:99, background:"var(--bg-hover)", border:"1px solid var(--border)",
              fontSize:11, color:"var(--text-main)",
            }}>
              <Paperclip size={11} color="var(--accent)"/> {a.name}
              <button onClick={() => setAttachments((p) => p.filter((_, k) => k !== idx))} style={{
                border:"none", background:"transparent", color:"var(--text-dim)", cursor:"pointer", display:"flex", padding:0,
              }}>
                <X size={11}/>
              </button>
            </span>
          ))}
        </div>
      )}

      {/* Modern Claude-stili Composer */}
      <div
        onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => { e.preventDefault(); setDragOver(false); addFiles(e.dataTransfer.files); }}
        style={{
          padding:"12px 22px 16px", background:"var(--bg-deep)",
          borderTop: attachments.length ? "none" : "1px solid var(--border)",
        }}
      >
        <input ref={fileRef} type="file" multiple accept=".py,.js,.jsx,.ts,.tsx,.json,.md,.txt,.log,.sh,.css,.html,.yml,.yaml"
          style={{ display:"none" }} onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        <div style={{
          maxWidth:860, margin:"0 auto",
          background: dragOver ? "var(--bg-hover)" : "var(--bg-card)",
          border: dragOver ? "1.5px dashed var(--accent)" : "1px solid var(--border)",
          borderRadius:"var(--radius-lg)", padding:"10px 12px 8px",
          boxShadow:"var(--shadow-md)", display:"flex", flexDirection:"column", gap:8,
        }}>
          <textarea value={input} onChange={e=>setInput(e.target.value)}
            onKeyDown={e=>{ if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send();} }}
            placeholder={connected ? (dragOver ? "Dosyayı buraya bırak…" : "Mert Swarm'a bir görev ver veya dosya sürükle-bırak…") : "Bağlantı bekleniyor…"}
            rows={2} disabled={!connected||streaming}
            style={{
              width:"100%", background:"transparent", border:"none", boxShadow:"none",
              color:"var(--text-main)", padding:"4px 6px", fontSize:14,
              fontFamily:"var(--font-ui)", resize:"none", outline:"none", lineHeight:1.55,
            }}/>
          <div style={{ display:"flex", alignItems:"center", justifyContent:"space-between", gap:8, paddingTop:4, borderTop:"1px solid var(--border)" }}>
            <div style={{ display:"flex", alignItems:"center", gap:6, flexWrap:"wrap" }}>
              <button onClick={() => fileRef.current?.click()} disabled={!connected||streaming}
                title="Dosya ekle (kod/log/metin)"
                style={{
                  display:"flex", alignItems:"center", gap:5, padding:"5px 9px",
                  borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
                  background:"var(--bg-deep)", color:"var(--text-muted)", fontSize:12, cursor:"pointer",
                }}>
                <Paperclip size={13}/> Dosya
              </button>
              {hasMediaRecorder && (
                <button onClick={toggleVoice} disabled={!connected||streaming||transcribing}
                  title={listening ? "Kaydı bitir ve yazıya çevir" : "Sesli komut kaydet (Mikrofon)"}
                  style={{
                    display:"flex", alignItems:"center", gap:5, padding:"5px 9px",
                    borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
                    background: listening ? "var(--red)" : "var(--bg-deep)",
                    color: listening ? "#fff" : "var(--text-muted)", fontSize:12, cursor:"pointer",
                  }}>
                  {listening ? <><MicOff size={13}/> Durdur</> : <><Mic size={13}/> Ses</>}
                </button>
              )}
              <button
                onClick={() => setSwarmMode((v) => !v)}
                title="Ekip Modu: 12 ajan planla-kodla-test et zinciriyle çalışır"
                style={{
                  display:"flex", alignItems:"center", gap:5, padding:"5px 10px",
                  borderRadius:"var(--radius-sm)", border:"1px solid var(--border)",
                  background: swarmMode ? "var(--accent-soft)" : "var(--bg-deep)",
                  color: swarmMode ? "#fff" : "var(--text-muted)", fontSize:12, fontWeight:600, cursor:"pointer",
                }}
              >
                <Zap size={12}/> {swarmMode ? "Ekip: AÇIK" : "Ekip Modu"}
              </button>
              <select value={role} onChange={e=>setRole(e.target.value)} style={{
                background:"var(--bg-deep)", border:"1px solid var(--border)", color:"var(--text-muted)",
                borderRadius:"var(--radius-sm)", padding:"5px 8px", fontSize:12, outline:"none", cursor:"pointer",
              }}>
                {ROLES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
            </div>
            <button onClick={send} disabled={(!input.trim()&&attachments.length===0)||!connected||streaming}
              style={{
                display:"flex", alignItems:"center", gap:6, padding:"6px 14px",
                background:"var(--accent-soft)", border:"none", color:"#fff",
                borderRadius:"var(--radius-sm)", fontSize:12, fontWeight:600, cursor:"pointer",
                opacity:((!input.trim()&&attachments.length===0)||!connected||streaming)?0.4:1,
                boxShadow:"var(--shadow-sm)",
              }}>
              <Send size={14}/> Gönder
            </button>
          </div>
        </div>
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
