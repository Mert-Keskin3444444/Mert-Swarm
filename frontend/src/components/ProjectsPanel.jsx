import React, { useEffect, useState } from "react";
import { FolderGit2, Rocket, Sparkles, Bug, Play, FolderOpen, Plus, GitBranch, RefreshCw } from "lucide-react";

const QUICK_TEMPLATES = [
  {
    id: "bug-hunt",
    icon: Bug,
    title: "Otomatik Bug Avı & Self-Heal",
    desc: "Projeyi tara, kritik hataları bul, testle düzelt ve kalıcı hafızaya ders olarak kaydet.",
    prompt: "Projeyi tara, en kritik 3 hatayı bul, düzelt, testlerini çalıştırıp doğrula ve çözümü hafızaya ders olarak kaydet.",
    color: "#f87171",
  },
  {
    id: "new-feature",
    icon: Sparkles,
    title: "Yeni Özellik Geliştir",
    desc: "Temiz mimariyle yeni bir özellik planla, kodla ve birim testleriyle doğrula.",
    prompt: "Yeni bir özellik geliştirmek istiyorum. Önce kısa mimari plan çıkar, onaylayınca kodla ve test et.",
    color: "#60a5fa",
  },
  {
    id: "mert-engine",
    icon: Rocket,
    title: "Mert Engine 4K60 Video",
    desc: "/workspace/video altındaki Mert Engine durumunu kontrol et ve video üretimine hazırlan.",
    prompt: "/workspace/video klasöründeki Mert Engine dosyalarını kontrol et ve mevcut durumu kısaca özetle.",
    color: "#a78bfa",
  },
];

export default function ProjectsPanel({ onLaunchPrompt }) {
  const [projects, setProjects] = useState(() => {
    try {
      const saved = localStorage.getItem("mert_swarm_projects");
      if (saved) return JSON.parse(saved);
    } catch { /* ignore */ }
    return [
      { id: "mert-swarm", name: "Mert Swarm Desktop", path: "/workspace/mert-swarm", tag: "Aktif", desc: "12 Ajanlı Otonom Kodlama & Masaüstü İstemci" },
      { id: "mert-engine", name: "Mert Engine Studio", path: "/workspace/video", tag: "4K60 AI Video", desc: "Wan 2.1 + LightX2V + VoxCPM2 Türkçe Video Motoru" },
    ];
  });
  const [newName, setNewName] = useState("");
  const [newPath, setNewPath] = useState("");
  const [gitFiles, setGitFiles] = useState([]);
  const [gitLoading, setGitLoading] = useState(false);

  async function fetchGitStatus() {
    setGitLoading(true);
    try {
      const key = new URLSearchParams(window.location.search).get("api_key") || localStorage.getItem("mert_swarm_api_key") || "";
      const res = await fetch("/api/git/status", { headers: key ? { "x-api-key": key } : {} });
      if (res.ok) {
        const data = await res.json();
        setGitFiles(data.files || []);
      }
    } catch { /* ignore */ } finally {
      setGitLoading(false);
    }
  }

  useEffect(() => { fetchGitStatus(); }, []);

  function addProject(e) {
    e.preventDefault();
    if (!newName.trim()) return;
    const item = {
      id: `proj-${Date.now()}`,
      name: newName.trim(),
      path: newPath.trim() || "/workspace",
      tag: "Özel",
      desc: "Kullanıcı tarafından eklenen çalışma alanı",
    };
    const next = [item, ...projects];
    setProjects(next);
    try { localStorage.setItem("mert_swarm_projects", JSON.stringify(next)); } catch { /* ignore */ }
    setNewName("");
    setNewPath("");
  }

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "28px 32px", maxWidth: 960, width: "100%", margin: "0 auto" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 24 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700, letterSpacing: "-0.4px", marginBottom: 4 }}>Projeler</h1>
          <p style={{ fontSize: 13, color: "var(--text-muted)" }}>Çalışma alanlarını yönet ve 12 ajanı tek tıkla göreve başlat.</p>
        </div>
        <button
          onClick={() => window.swarm?.openTargetFolder?.()}
          style={{
            display: "flex", alignItems: "center", gap: 8, padding: "8px 14px",
            borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
            background: "var(--bg-card)", color: "var(--text-main)", fontSize: 13, cursor: "pointer",
          }}
        >
          <FolderOpen size={15} /> Yerel Klasörü Aç
        </button>
      </div>

      {/* Proje Kartları */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 14, marginBottom: 28 }}>
        {projects.map((p) => (
          <div key={p.id} style={{
            background: "var(--bg-card)", border: "1px solid var(--border)",
            borderRadius: "var(--radius)", padding: 18, display: "flex", flexDirection: "column", gap: 10,
            boxShadow: "var(--shadow-sm)",
          }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <FolderGit2 size={17} color="var(--accent)" />
                <span style={{ fontWeight: 600, fontSize: 14 }}>{p.name}</span>
              </div>
              <span style={{
                fontSize: 11, padding: "2px 8px", borderRadius: 99,
                background: "var(--accent-soft)", color: "var(--accent)", fontWeight: 600,
              }}>{p.tag}</span>
            </div>
            <p style={{ fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>{p.desc}</p>
            <code style={{ fontSize: 11, color: "var(--text-dim)", background: "var(--bg-deep)", padding: "4px 8px", borderRadius: 6 }}>
              {p.path}
            </code>
            <button
              onClick={() => onLaunchPrompt(`${p.path} projesinin son durumunu incele ve bana kısa özet ver.`)}
              style={{
                marginTop: "auto", display: "flex", alignItems: "center", justifyContent: "center", gap: 6,
                padding: "8px 12px", borderRadius: "var(--radius-sm)", border: "none",
                background: "var(--accent)", color: "#fff", fontSize: 12, fontWeight: 600, cursor: "pointer",
              }}
            >
              <Play size={13} /> Ajanları Başlat
            </button>
          </div>
        ))}
      </div>

      {/* Yeni Proje Ekle */}
      <form onSubmit={addProject} style={{
        display: "flex", gap: 10, marginBottom: 32, padding: 14,
        background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)",
      }}>
        <input
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder="Yeni proje adı (ör. Otomasyon Botu)..."
          style={{
            flex: 1, padding: "8px 12px", borderRadius: "var(--radius-sm)",
            border: "1px solid var(--border)", background: "var(--bg-deep)", color: "var(--text-main)", fontSize: 13,
          }}
        />
        <input
          value={newPath}
          onChange={(e) => setNewPath(e.target.value)}
          placeholder="Dizin yolu (ör. /workspace/bot)"
          style={{
            flex: 1, padding: "8px 12px", borderRadius: "var(--radius-sm)",
            border: "1px solid var(--border)", background: "var(--bg-deep)", color: "var(--text-main)", fontSize: 13,
          }}
        />
        <button type="submit" style={{
          display: "flex", alignItems: "center", gap: 6, padding: "8px 16px",
          borderRadius: "var(--radius-sm)", border: "none", background: "var(--bg-hover)",
          color: "var(--text-main)", fontSize: 13, fontWeight: 600, cursor: "pointer",
        }}>
          <Plus size={15} /> Ekle
        </button>
      </form>

      {/* Hızlı Görev Şablonları */}
      <h2 style={{ fontSize: 15, fontWeight: 600, marginBottom: 12, color: "var(--text-muted)" }}>Hızlı Görev Şablonları</h2>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 12, marginBottom: 28 }}>
        {QUICK_TEMPLATES.map(({ id, icon: Icon, title, desc, prompt, color }) => (
          <button
            key={id}
            onClick={() => onLaunchPrompt(prompt)}
            style={{
              textAlign: "left", padding: 16, borderRadius: "var(--radius)",
              border: "1px solid var(--border)", background: "var(--bg-card)",
              color: "var(--text-main)", cursor: "pointer", display: "flex", flexDirection: "column", gap: 8,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Icon size={16} color={color} />
              <span style={{ fontWeight: 600, fontSize: 13 }}>{title}</span>
            </div>
            <span style={{ fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>{desc}</span>
          </button>
        ))}
      </div>

      {/* Canlı Değişen Dosyalar (git status) */}
      <div style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: "var(--radius)", padding: 16 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <GitBranch size={15} color="var(--accent)" />
            <span style={{ fontSize: 14, fontWeight: 600 }}>Değişen Dosyalar ({gitFiles.length})</span>
          </div>
          <button onClick={fetchGitStatus} disabled={gitLoading} style={{
            display: "flex", alignItems: "center", gap: 5, padding: "5px 10px",
            borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
            background: "var(--bg-deep)", color: "var(--text-muted)", fontSize: 11, cursor: "pointer",
          }}>
            <RefreshCw size={12} /> Yenile
          </button>
        </div>
        {gitFiles.length === 0 ? (
          <div style={{ fontSize: 12, color: "var(--text-dim)" }}>Çalışma alanı temiz — bekleyen dosya değişikliği yok.</div>
        ) : (
          <pre style={{ margin: 0, fontSize: 12, maxHeight: 180, overflowY: "auto" }}>
            {gitFiles.join("\n")}
          </pre>
        )}
      </div>
    </div>
  );
}
