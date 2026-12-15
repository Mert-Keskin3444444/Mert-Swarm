import { useCallback, useEffect, useState } from "react";

// FAZ 4 — Model Seçici veri katmanı.
//
// API sözleşmesi (H2 ile koordine edilecek, henüz main'de değil):
//   GET    /api/models           -> { activeModelId: string, models: Model[] }
//   POST   /api/models/switch    -> body { modelId } -> { ok, status: "switching"|"error", message? }
//   DELETE /api/models/:id/cache -> { ok, message? }
//
// Model = {
//   id, name, badge,            // "Qwen3-Coder", "30B MoE · Native Tools"
//   vramGb, diskGb,
//   downloadStatus,              // "downloaded" | "not_downloaded" | "downloading"
//   a40Supported,                // false → pasif, sadece bilgi kartı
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
    vramGb: 24,
    diskGb: 58,
    downloadStatus: "downloaded",
    a40Supported: true,
    active: true,
  },
  {
    id: "qwen2.5-coder-32b-awq",
    name: "Qwen2.5-Coder",
    badge: "32B AWQ · Emniyet Kemeri",
    vramGb: 19,
    diskGb: 21,
    downloadStatus: "downloaded",
    a40Supported: true,
    active: false,
  },
  {
    id: "qwen4",
    name: "Qwen 4",
    badge: "Yakında A40",
    vramGb: 40,
    diskGb: 80,
    downloadStatus: "not_downloaded",
    a40Supported: false,
    active: false,
  },
];

async function _fetchJson(url, opts) {
  const resp = await fetch(url, opts);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

export function useModels() {
  const [models, setModels] = useState([]);
  const [activeModelId, setActiveModelId] = useState(null);
  const [usingMock, setUsingMock] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [switchStatus, setSwitchStatus] = useState(""); // "" | "switching" | "error"
  const [switchMessage, setSwitchMessage] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await _fetchJson("/api/models");
      setModels(data.models || []);
      setActiveModelId(data.activeModelId ?? null);
      setUsingMock(false);
    } catch {
      // H2'nin endpoint'i henüz main'de değil — mock veriyle devam et.
      setModels(_MOCK_MODELS);
      setActiveModelId(_MOCK_MODELS.find(m => m.active)?.id ?? null);
      setUsingMock(true);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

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

  return { models, activeModelId, usingMock, switching, switchStatus, switchMessage, switchModel, deleteCache };
}
