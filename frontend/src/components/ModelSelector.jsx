import React from "react";
import { Check, Download, HardDrive, Lock, Trash2 } from "lucide-react";
import { useModels } from "../hooks/useModels";

function sizeLabel(model) {
  return `${model.vramGb} GB VRAM · ${model.diskGb} GB disk`;
}

function downloadLabel(status) {
  if (status === "downloaded") return "İndirildi";
  if (status === "downloading") return "İndiriliyor…";
  return "İndirilecek";
}

function ModelCard({ model, switching, onSwitch, onDeleteCache }) {
  const disabled = !model.a40Supported;
  const canDeleteCache = model.downloadStatus === "downloaded" && !model.active;

  return (
    <div style={{
      display: "flex", flexDirection: "column", gap: 6, minWidth: 200,
      border: `1px solid ${model.active ? "var(--accent-soft)" : "var(--border)"}`,
      borderRadius: "var(--radius-sm)", padding: "8px 10px",
      background: model.active ? "var(--bg-hover)" : "var(--bg-deep)",
      opacity: disabled ? 0.55 : 1,
    }}>
      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
        {model.active && <Check size={13} color="var(--accent)" />}
        {disabled && <Lock size={12} color="var(--text-dim)" />}
        <span style={{ fontSize: 13, fontWeight: 600 }}>{model.name}</span>
      </div>
      <span style={{ fontSize: 11, color: "var(--text-muted)" }}>{model.badge}</span>
      <span style={{ fontSize: 11, color: "var(--text-dim)" }}>{sizeLabel(model)}</span>
      <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
        <HardDrive size={11} color="var(--text-dim)" />
        <span style={{ fontSize: 11, color: model.downloadStatus === "downloaded" ? "var(--green)" : "var(--text-dim)" }}>
          {downloadLabel(model.downloadStatus)}
        </span>
      </div>

      {disabled ? (
        <span style={{ fontSize: 10, color: "var(--text-dim)", marginTop: 2 }}>
          A40'ta henüz desteklenmiyor — yalnızca bilgi kartı.
        </span>
      ) : (
        <div style={{ display: "flex", gap: 6, marginTop: 2 }}>
          <button
            onClick={() => onSwitch(model.id)}
            disabled={model.active || switching}
            title={model.active ? "Zaten aktif" : "Bu modele geç"}
            style={{
              flex: 1, display: "flex", alignItems: "center", justifyContent: "center", gap: 4,
              padding: "5px 8px", borderRadius: "var(--radius-sm)",
              border: "1px solid var(--border)", background: model.active ? "transparent" : "var(--accent-soft)",
              color: model.active ? "var(--text-dim)" : "#fff",
              fontSize: 11, cursor: (model.active || switching) ? "default" : "pointer",
              opacity: switching && !model.active ? 0.5 : 1,
            }}>
            {model.downloadStatus !== "downloaded" && !model.active && <Download size={11} />}
            {model.active ? "Aktif" : "Kullan"}
          </button>
          {canDeleteCache && (
            <button
              onClick={() => onDeleteCache(model.id)}
              title="İndirilmiş modeli diskten sil"
              disabled={switching}
              style={{
                display: "flex", alignItems: "center", justifyContent: "center",
                padding: "5px 8px", borderRadius: "var(--radius-sm)",
                border: "1px solid var(--border)", background: "transparent",
                color: "var(--red)", fontSize: 11, cursor: switching ? "default" : "pointer",
              }}>
              <Trash2 size={12} />
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export default function ModelSelector() {
  const { models, switching, switchStatus, switchMessage, switchModel, deleteCache } = useModels();

  if (!models.length) return null;

  return (
    <div style={{ borderTop: "1px solid var(--border)", background: "var(--bg-panel)" }}>
      {switchStatus === "switching" && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, padding: "4px 16px",
          fontSize: 11, color: "var(--accent)", background: "var(--bg-hover)" }}>
          <span>⟳</span><span>{switchMessage}</span>
        </div>
      )}
      {switchStatus === "error" && (
        <div style={{ padding: "4px 16px", fontSize: 11, color: "var(--red)", background: "var(--bg-hover)" }}>
          {switchMessage}
        </div>
      )}
      <div style={{ display: "flex", gap: 8, padding: "10px 16px", overflowX: "auto" }}>
        {models.map(model => (
          <ModelCard key={model.id} model={model} switching={switching}
            onSwitch={switchModel} onDeleteCache={deleteCache} />
        ))}
      </div>
    </div>
  );
}
