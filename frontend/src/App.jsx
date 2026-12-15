import React, { useState } from "react";
import { useSwarm } from "./hooks/useSwarm";

// Paneller — kendi dosyalarından import
import LeftPanel     from "./components/LeftPanel";
import ChatPanel     from "./components/ChatPanel";
import RightPanel    from "./components/RightPanel";
import SettingsPanel from "./components/SettingsPanel";
import ProjectsPanel from "./components/ProjectsPanel";
import PinnedPanel   from "./components/PinnedPanel";
import RunPodPanel   from "./components/RunPodPanel";

export default function App() {
  const [activeNav, setActiveNav] = useState("new");
  const { agentStatus, connected, authError, streamBuffer, streaming, lastError, sendMessage } = useSwarm();

  function handleLaunchPrompt(text) {
    setActiveNav("new");
    if (text && sendMessage) {
      sendMessage("koordinator", text);
    }
  }

  return (
    <div style={{ display:"flex", height:"100vh", overflow:"hidden", background:"var(--bg-deep)" }}>
      <LeftPanel onNav={setActiveNav} activeId={activeNav} />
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
          <ChatPanel onSend={sendMessage} streamBuffer={streamBuffer} streaming={streaming} connected={connected} lastError={lastError} />
        )}
      </main>
      <RightPanel agentStatus={agentStatus} />
    </div>
  );
}
