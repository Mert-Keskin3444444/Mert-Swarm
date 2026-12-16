import React, { useEffect, useState } from "react";
import { useSwarm } from "./hooks/useSwarm";

// Paneller — kendi dosyalarından import
import LeftPanel      from "./components/LeftPanel";
import ChatPanel      from "./components/ChatPanel";
import RightPanel     from "./components/RightPanel";
import SettingsPanel  from "./components/SettingsPanel";
import ProjectsPanel  from "./components/ProjectsPanel";
import PinnedPanel    from "./components/PinnedPanel";
import RunPodPanel    from "./components/RunPodPanel";
import CommandPalette from "./components/CommandPalette";

function makeInitialMsg() {
  return {
    role: "assistant",
    content: "Merhaba! Ben Mert Swarm koordinatörüyüm. Ne yapmamı istiyorsun?",
    agent: "Koordinatör",
  };
}

function loadSessions() {
  try {
    const raw = localStorage.getItem("mert_swarm_sessions_v1");
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) return parsed;
    }
  } catch { /* ignore */ }
  return [{ id: `chat-${Date.now()}`, title: "Yeni Sohbet", updatedAt: Date.now(), messages: [makeInitialMsg()] }];
}

export default function App() {
  const [activeNav, setActiveNav] = useState("new");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [sessions, setSessions] = useState(() => loadSessions());
  const [activeSessionId, setActiveSessionId] = useState(() => null);
  const { agentStatus, connected, authError, streamBuffer, streaming, lastError, sendMessage } = useSwarm();

  const currentId = activeSessionId && sessions.some((s) => s.id === activeSessionId)
    ? activeSessionId
    : sessions[0].id;
  const activeSession = sessions.find((s) => s.id === currentId) || sessions[0];

  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  function persistSessions(next) {
    setSessions(next);
    try { localStorage.setItem("mert_swarm_sessions_v1", JSON.stringify(next.slice(0, 30))); } catch { /* ignore */ }
  }

  function handleMessagesChange(targetSessionId, updater) {
    setSessions((prev) => {
      const next = prev.map((s) => {
        if (s.id !== targetSessionId) return s;
        const msgs = typeof updater === "function" ? updater(s.messages) : updater;
        const firstUser = msgs.find((m) => m.role === "user");
        const title = firstUser ? firstUser.content.slice(0, 34).trim() : s.title;
        return { ...s, title: title || "Yeni Sohbet", updatedAt: Date.now(), messages: msgs };
      });
      try { localStorage.setItem("mert_swarm_sessions_v1", JSON.stringify(next.slice(0, 30))); } catch { /* ignore */ }
      return next;
    });
  }

  function handleNewChat() {
    const freshId = `chat-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const fresh = { id: freshId, title: "Yeni Sohbet", updatedAt: Date.now(), messages: [makeInitialMsg()] };
    setSessions((prev) => {
      const next = [fresh, ...prev];
      try { localStorage.setItem("mert_swarm_sessions_v1", JSON.stringify(next.slice(0, 30))); } catch { /* ignore */ }
      return next;
    });
    setActiveSessionId(freshId);
    setActiveNav("new");
    try {
      const key = new URLSearchParams(window.location.search).get("api_key") || localStorage.getItem("mert_swarm_api_key") || "";
      if (key) {
        fetch("/api/reset", {
          method: "POST",
          headers: { "Content-Type": "application/json", "x-api-key": key },
          body: JSON.stringify({ role: null }),
        }).catch(() => {});
      }
    } catch { /* ignore */ }
  }

  function handleSelectSession(id) {
    setActiveSessionId(id);
    setActiveNav("new");
  }

  function handleDeleteSession(id) {
    const remaining = sessions.filter((s) => s.id !== id);
    if (remaining.length === 0) {
      handleNewChat();
      return;
    }
    persistSessions(remaining);
    if (currentId === id) setActiveSessionId(remaining[0].id);
  }

  function handleLaunchPrompt(text) {
    setActiveNav("new");
    if (text && sendMessage) {
      handleMessagesChange(activeSession.id, (prev) => [...prev, { role: "user", content: text }]);
      sendMessage("koordinator", text);
    }
  }

  return (
    <div style={{ display:"flex", height:"100vh", overflow:"hidden", background:"var(--bg-deep)" }}>
      <LeftPanel
        onNav={(id) => (id === "new" ? handleNewChat() : setActiveNav(id))}
        activeId={activeNav}
        sessions={sessions}
        activeSessionId={activeSession.id}
        onSelectSession={handleSelectSession}
        onDeleteSession={handleDeleteSession}
      />
      <main style={{ flex:1, display:"flex", flexDirection:"column", overflow:"hidden", minWidth:0 }}>
        {authError && activeNav !== "settings" && (
          <div style={{ display:"flex", alignItems:"center", justifyContent:"space-between",
            gap:12, padding:"8px 16px", background:"var(--red)", color:"#fff", fontSize:12 }}>
            <span>⚠ Backend API Key gerekli veya hatalı — bağlantı reddediliyor.</span>
            <button onClick={() => setActiveNav("settings")} style={{
              background:"rgba(255,255,255,0.2)", border:"none", color:"#fff",
              borderRadius:"var(--radius-sm)", padding:"4px 10px", fontSize:11, cursor:"pointer" }}>
              Ayarlar'a git
            </button>
          </div>
        )}
        {activeNav === "settings" ? (
          <SettingsPanel />
        ) : activeNav === "projects" ? (
          <ProjectsPanel onLaunchPrompt={handleLaunchPrompt} />
        ) : activeNav === "pinned" ? (
          <PinnedPanel onLaunchPrompt={handleLaunchPrompt} />
        ) : activeNav === "runpod" ? (
          <RunPodPanel />
        ) : (
          <ChatPanel
            key={activeSession.id}
            messages={activeSession.messages}
            onMessagesChange={(updater) => handleMessagesChange(activeSession.id, updater)}
            sessionTitle={activeSession.title}
            onSend={sendMessage}
            streamBuffer={streamBuffer}
            streaming={streaming}
            connected={connected}
            lastError={lastError}
          />
        )}
      </main>
      <RightPanel agentStatus={agentStatus} />
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onAction={(id) => {
          if (id === "new") handleNewChat();
          else if (id === "audit") setActiveNav("runpod");
          else setActiveNav(id);
        }}
      />
    </div>
  );
}
