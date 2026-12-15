import { useCallback, useEffect, useState } from "react";

// FAZ 4 — Model Seçici veri katmanı.
//
// API sözleşmesi (H2 ile netleşti, thread cmsg_019UNDam6MyYHZakJE68R16rQoNcBDUPFisV7Xfty8PysY):
//   GET    /api/models           -> { activeModelId, vllmReady, diskFreeGb, models: Model[] }
//   POST   /api/models/switch    -> body { modelId } -> { ok, status: "switching"|"error", message? }
//   DELETE /api/models/:id/cache -> { ok, message? }
//     (aktif model ve emniyet-kemeri modeli silinemez — backend ok:false + message döner)
//
// Model = {
//   id, name, badge,            // "Qwen3-Coder", "30B MoE · Native Tools"
//   downloadStatus,              // "downloaded" | "not_downloaded" | "downloading"
//   a40Supported, selectable,    // selectable:false → pasif, sadece bilgi kartı (a40Supported:false iken hep false)
//   active,
// }
//
// Backend uçları main'e inene kadar bu hook mock veriyle çalışır (fetch
// 404/ağ hatası alırsa sessizce mock'a düşer) — böylece UI, gerçek
// entegrasyon H2'nin PR'ı merge olduğunda sadece endpoint'lerin canlanmasıyla
// çalışır hale gelir, ek kod değişikliği gerekmez.
const _MOCK_MODELS = [
  {
    id: "qwen3-coder-30b-moe",
    name: "Qwen3-Coder",
    badge: "30B MoE · Native Tools",
    downloadStatus: "downloaded",
    a40Supported: true,
    selectable: true,
    active: true,
  },
  {
    id: "qwen2.5-coder-32b-awq",
    name: "Qwen2.5-Coder",
    badge: "32B AWQ · Emniyet Kemeri",
    downloadStatus: "downloaded",
    a40Supported: true,
    selectable: true,
    active: false,
  },
  {
    id: "qwen4-35b-a3b",
    name: "Qwen 4",
    badge: "A40 vLLM desteği bekleniyor",
    downloadStatus: "not_downloaded",
    a40Supported: false,
    selectable: false,
    active: false,
  },
];
const _MOCK_DISK_FREE_GB = 312;

// useSwarm.js'teki WS bağlantısıyla aynı desen: backend fail-closed (PR #43)
// olduğundan x-api-key her /api/models* isteğine eklenmezse 401/503 alınır
// ve hook sessizce mock'a düşer — gerçek backend'e bağlıyken bile hep sahte
// liste görünür. Anahtar sayfa URL'inden (?api_key=...) okunur.
const _API_KEY = new URLSearchParams(location.search).get("api_key") || "";

async function _fetchJson(url, opts = {}) {
  const resp = await fetch(url, {
    ...opts,
    headers: { ...(_API_KEY ? { "x-api-key": _API_KEY } : {}), ...(opts.headers || {}) },
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

export function useModels() {
  const [models, setModels] = useState([]);
  const [activeModelId, setActiveModelId] = useState(null);
  const [vllmReady, setVllmReady] = useState(true);
  const [diskFreeGb, setDiskFreeGb] = useState(null);
  const [usingMock, setUsingMock] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [switchStatus, setSwitchStatus] = useState(""); // "" | "switching" | "error"
  const [switchMessage, setSwitchMessage] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await _fetchJson("/api/models");
      setModels(data.models || []);
      setActiveModelId(data.activeModelId ?? null);
      setVllmReady(data.vllmReady ?? true);
      setDiskFreeGb(data.diskFreeGb ?? null);
      setUsingMock(false);
    } catch {
      // H2'nin endpoint'i henüz main'de değil — mock veriyle devam et.
      setModels(_MOCK_MODELS);
      setActiveModelId(_MOCK_MODELS.find(m => m.active)?.id ?? null);
      setVllmReady(true);
      setDiskFreeGb(_MOCK_DISK_FREE_GB);
      setUsingMock(true);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // Y1 bulgusu: switch_model backend tarafında _active_model_id'yi ANINDA
  // günceller (bu yüzden switch sonrası tek seferlik load() aktif rozeti
  // doğru gösteriyor), ama vLLM yeniden yüklenmesi arka planda dakikalarca
  // sürebilir ve vllmReady true olduğunda hiçbir şey bunu tekrar sorgulamıyordu
  // — "vLLM hazırlanıyor" rozeti vLLM gerçekten hazır olduktan sonra bile
  // süresiz takılı kalıyordu (stale badge). vllmReady false olduğu sürece
  // periyodik olarak tekrar sorgula, true olunca durdur.
  useEffect(() => {
    if (usingMock || vllmReady) return;
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, [usingMock, vllmReady, load]);

  const switchModel = useCallback(async (modelId) => {
    setSwitching(true);
    setSwitchStatus("switching");
    setSwitchMessage("Model değiştiriliyor / vLLM hazırlanıyor…");
    try {
      if (usingMock) {
        await new Promise(r => setTimeout(r, 900));
        setModels(prev => prev.map(m => ({ ...m, active: m.id === modelId })));
        setActiveModelId(modelId);
        setSwitchStatus("");
        setSwitchMessage("");
      } else {
        const result = await _fetchJson("/api/models/switch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ modelId }),
        });
        if (!result.ok) {
          setSwitchStatus("error");
          setSwitchMessage(result.message || "Model değiştirilemedi.");
        } else {
          await load();
          setSwitchStatus("");
          setSwitchMessage("");
        }
      }
    } catch (e) {
      setSwitchStatus("error");
      setSwitchMessage(e?.message || "Model değiştirilemedi.");
    } finally {
      setSwitching(false);
    }
  }, [usingMock, load]);

  const deleteCache = useCallback(async (modelId) => {
    if (usingMock) {
      setModels(prev => prev.map(m => m.id === modelId ? { ...m, downloadStatus: "not_downloaded" } : m));
      return { ok: true };
    }
    try {
      const result = await _fetchJson(`/api/models/${encodeURIComponent(modelId)}/cache`, { method: "DELETE" });
      await load();
      return result;
    } catch (e) {
      return { ok: false, message: e?.message || "Cache silinemedi." };
    }
  }, [usingMock, load]);

  return {
    models, activeModelId, vllmReady, diskFreeGb, usingMock,
    switching, switchStatus, switchMessage, switchModel, deleteCache,
  };
}
