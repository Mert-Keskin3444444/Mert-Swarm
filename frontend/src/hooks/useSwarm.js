import { useEffect, useRef, useState, useCallback } from "react";

// Aynı sunucudan geldiği için relative path yeterli.
// MERT_SWARM_API_KEY set edilmişse backend /ws'yi reddeder (fail-closed) —
// anahtar sayfa URL'ine ?api_key=... olarak eklenerek buraya taşınır
// (RunPod proxy URL'i zaten aynı şekilde bir "bilen erişir" sırrı).
const _apiKey = new URLSearchParams(location.search).get("api_key") || "";
const WS_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws${
  _apiKey ? `?api_key=${encodeURIComponent(_apiKey)}` : ""
}`;

// Backend /ws'yi anahtarsız/yanlış anahtarla reddederken bu kodla kapatır
// (bkz. backend/api/app.py) — "sessizce 401 alıp kullanıcıyı şaşırtma"
// bulgusuna karşı: sonsuz sessiz retry yerine açık bir uyarı gösterilir.
const WS_AUTH_CLOSE_CODE = 4401;

export function useSwarm() {
  const [agentStatus, setAgentStatus] = useState({ working:[], review:[], waiting:[], idle:[] });
  const [connected,   setConnected]   = useState(false);
  const [authError,   setAuthError]   = useState(false);
  const [streamBuffer, setStreamBuffer] = useState("");
  const [streaming,   setStreaming]   = useState(false);
  const [lastError,   setLastError]   = useState(null);
  const ws = useRef(null);

  const connect = useCallback(() => {
    if (ws.current?.readyState === WebSocket.OPEN) return;
    const socket = new WebSocket(WS_URL);
    socket.onopen  = () => { setConnected(true); setAuthError(false); };
    socket.onclose = (e) => {
      setConnected(false);
      setAuthError(e.code === WS_AUTH_CLOSE_CODE);
      // Bağlantı sohbet akışı ortasında koparsa "streaming" sonsuza kadar
      // true kalıp sohbet kutusunu kilitli bırakmasın — yeniden bağlanınca
      // zaten sunucu tarafında da o isteğin devamı gelmeyecek.
      setStreaming(false);
      setTimeout(connect, e.code === WS_AUTH_CLOSE_CODE ? 10000 : 3000);
    };
    socket.onerror = () => socket.close();
    socket.onmessage = async (e) => {
      const msg = JSON.parse(e.data);
      if (msg.type === "status_update")  setAgentStatus(msg.data);
      else if (msg.type === "stream_start") { setStreaming(true); setStreamBuffer(""); setLastError(null); }
      else if (msg.type === "stream_chunk") setStreamBuffer(p => p + msg.chunk);
      else if (msg.type === "stream_end")   setStreaming(false);
      // Backend her zaman error'dan sonra stream_end de gönderir (bkz.
      // backend/api/app.py), ama burada da streaming'i düşürmek "Yanıt
      // üretiliyor..."da kalıcı kilitlenmeye karşı ikinci bir güvence.
      else if (msg.type === "error") { setStreaming(false); setLastError(msg.message || "Bilinmeyen hata"); }
      // Yerel Yürütme Köprüsü (Tam Otonom Mod, bkz. CLAUDE.md §1b): bu mesajı
      // KENDİMİZ işlemeyiz — gerçek fs/terminal erişimi olan Electron ana
      // sürecine (preload köprüsü üzerinden) devrederiz, sonucu aynı soketten
      // geri göndeririz. window.swarm yoksa (tarayıcıda, masaüstü dışı
      // çalıştırılıyorsa) backend'in sonsuza dek beklememesi için hemen
      // "bu istemci yerel yürütme destekleMİyor" hatası döneriz.
      else if (msg.type === "local_exec_request") {
        const { id, ...request } = msg;
        let result;
        if (window.swarm?.localExec) {
          result = await window.swarm.localExec(request);
        } else {
          result = { ok: false, error: "Bu istemci yerel yürütmeyi desteklemiyor (masaüstü uygulaması gerekir)." };
        }
        if (ws.current?.readyState === WebSocket.OPEN) {
          ws.current.send(JSON.stringify({ type: "local_exec_result", id, ...result }));
        }
      }
    };
    ws.current = socket;
  }, []);

  useEffect(() => { connect(); return () => ws.current?.close(); }, [connect]);

  const sendMessage = useCallback((role, message) => {
    if (ws.current?.readyState === WebSocket.OPEN)
      ws.current.send(JSON.stringify({ type: "chat", role, message }));
  }, []);

  return { agentStatus, connected, authError, streamBuffer, streaming, lastError, sendMessage };
}
