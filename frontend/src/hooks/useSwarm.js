import { useEffect, useRef, useState, useCallback } from "react";

// Aynı sunucudan geldiği için relative path yeterli.
// MERT_SWARM_API_KEY set edilmişse backend /ws'yi reddeder (fail-closed) —
// anahtar sayfa URL'ine ?api_key=... olarak eklenerek buraya taşınır
// (RunPod proxy URL'i zaten aynı şekilde bir "bilen erişir" sırrı).
const _apiKey = new URLSearchParams(location.search).get("api_key") || "";
const WS_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws${
  _apiKey ? `?api_key=${encodeURIComponent(_apiKey)}` : ""
}`;

export function useSwarm() {
  const [agentStatus, setAgentStatus] = useState({ working:[], review:[], waiting:[], idle:[] });
  const [connected,   setConnected]   = useState(false);
  const [streamBuffer, setStreamBuffer] = useState("");
  const [streaming,   setStreaming]   = useState(false);
  const ws = useRef(null);

  const connect = useCallback(() => {
    if (ws.current?.readyState === WebSocket.OPEN) return;
    const socket = new WebSocket(WS_URL);
    socket.onopen  = () => setConnected(true);
    socket.onclose = () => { setConnected(false); setTimeout(connect, 3000); };
    socket.onerror = () => socket.close();
    socket.onmessage = (e) => {
      const msg = JSON.parse(e.data);
      if (msg.type === "status_update")  setAgentStatus(msg.data);
      else if (msg.type === "stream_start") { setStreaming(true); setStreamBuffer(""); }
      else if (msg.type === "stream_chunk") setStreamBuffer(p => p + msg.chunk);
      else if (msg.type === "stream_end")   setStreaming(false);
    };
    ws.current = socket;
  }, []);

  useEffect(() => { connect(); return () => ws.current?.close(); }, [connect]);

  const sendMessage = useCallback((role, message) => {
    if (ws.current?.readyState === WebSocket.OPEN)
      ws.current.send(JSON.stringify({ type: "chat", role, message }));
  }, []);

  return { agentStatus, connected, streamBuffer, streaming, sendMessage };
}
