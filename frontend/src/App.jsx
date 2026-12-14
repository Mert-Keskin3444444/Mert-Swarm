import React, { useState } from "react";
import { useSwarm } from "./hooks/useSwarm";

// Paneller — kendi dosyalarından import
import LeftPanel  from "./components/LeftPanel";
import ChatPanel  from "./components/ChatPanel";
import RightPanel from "./components/RightPanel";

export default function App() {
  const [activeNav, setActiveNav] = useState("new");
  const { agentStatus, connected, streamBuffer, streaming, sendMessage } = useSwarm();

  return (
    <div style={{ display:"flex", height:"100vh", overflow:"hidden", background:"var(--bg-deep)" }}>
      <LeftPanel onNav={setActiveNav} activeId={activeNav} />
      <main style={{ flex:1, display:"flex", flexDirection:"column", overflow:"hidden", minWidth:0 }}>
        <ChatPanel onSend={sendMessage} streamBuffer={streamBuffer} streaming={streaming} connected={connected} />
      </main>
      <RightPanel agentStatus={agentStatus} />
    </div>
  );
}
