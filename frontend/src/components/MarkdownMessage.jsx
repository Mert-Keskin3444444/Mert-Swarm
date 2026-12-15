import React, { useState } from "react";
import { Copy, Check } from "lucide-react";

function CodeBlock({ lang, code }) {
  const [copied, setCopied] = useState(false);

  function handleCopy() {
    navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    }).catch(() => {});
  }

  return (
    <div style={{
      margin: "8px 0", borderRadius: "var(--radius-sm)", overflow: "hidden",
      border: "1px solid var(--border)", background: "var(--bg-deep)",
    }}>
      <div style={{
        display: "flex", alignItems: "center", justifyContent: "space-between",
        padding: "5px 10px", background: "var(--bg-hover)",
        borderBottom: "1px solid var(--border)", fontSize: 11, color: "var(--text-muted)",
      }}>
        <span style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>{lang || "kod"}</span>
        <button
          onClick={handleCopy}
          style={{
            display: "flex", alignItems: "center", gap: 4, border: "none",
            background: "transparent", color: copied ? "var(--green)" : "var(--text-muted)",
            fontSize: 11, cursor: "pointer", padding: "2px 6px", borderRadius: 4,
          }}
        >
          {copied ? <><Check size={12} /> Kopyalandı</> : <><Copy size={12} /> Kopyala</>}
        </button>
      </div>
      <pre style={{ margin: 0, border: "none", borderRadius: 0, background: "transparent", padding: "10px 12px" }}>
        <code>{code}</code>
      </pre>
    </div>
  );
}

function renderInline(text) {
  const tokens = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g);
  return tokens.map((tok, i) => {
    if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
      return (
        <code key={i} style={{
          background: "var(--bg-hover)", padding: "1px 5px", borderRadius: 4,
          fontSize: "0.9em", fontFamily: "var(--font-mono)", border: "1px solid var(--border)",
        }}>
          {tok.slice(1, -1)}
        </code>
      );
    }
    if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
      return <strong key={i} style={{ fontWeight: 700 }}>{tok.slice(2, -2)}</strong>;
    }
    if (tok.startsWith("*") && tok.endsWith("*") && tok.length > 2) {
      return <em key={i}>{tok.slice(1, -1)}</em>;
    }
    return <React.Fragment key={i}>{tok}</React.Fragment>;
  });
}

function TextBlock({ text }) {
  const lines = text.split("\n");
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      {lines.map((line, i) => {
        if (!line.trim()) return <div key={i} style={{ height: 4 }} />;
        const h3 = line.match(/^###\s+(.*)/);
        if (h3) return <div key={i} style={{ fontSize: 14, fontWeight: 700, marginTop: 6 }}>{renderInline(h3[1])}</div>;
        const h2 = line.match(/^##\s+(.*)/);
        if (h2) return <div key={i} style={{ fontSize: 15, fontWeight: 700, marginTop: 8 }}>{renderInline(h2[1])}</div>;
        const h1 = line.match(/^#\s+(.*)/);
        if (h1) return <div key={i} style={{ fontSize: 16, fontWeight: 800, marginTop: 8 }}>{renderInline(h1[1])}</div>;
        const bullet = line.match(/^\s*[-*]\s+(.*)/);
        if (bullet) {
          return (
            <div key={i} style={{ display: "flex", gap: 8, paddingLeft: 6 }}>
              <span style={{ color: "var(--accent)", fontWeight: 700 }}>•</span>
              <span style={{ flex: 1, wordBreak: "break-word" }}>{renderInline(bullet[1])}</span>
            </div>
          );
        }
        const num = line.match(/^\s*(\d+)\.\s+(.*)/);
        if (num) {
          return (
            <div key={i} style={{ display: "flex", gap: 8, paddingLeft: 6 }}>
              <span style={{ color: "var(--accent)", fontWeight: 600, minWidth: 16 }}>{num[1]}.</span>
              <span style={{ flex: 1, wordBreak: "break-word" }}>{renderInline(num[2])}</span>
            </div>
          );
        }
        return <div key={i} style={{ wordBreak: "break-word" }}>{renderInline(line)}</div>;
      })}
    </div>
  );
}

export default function MarkdownMessage({ content }) {
  const parts = String(content || "").split(/(```[\s\S]*?```)/g);
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      {parts.map((part, i) => {
        if (part.startsWith("```") && part.endsWith("```")) {
          const inner = part.slice(3, -3);
          const nl = inner.indexOf("\n");
          const lang = nl === -1 ? "" : inner.slice(0, nl).trim();
          const code = nl === -1 ? inner : inner.slice(nl + 1).replace(/\n$/, "");
          return <CodeBlock key={i} lang={lang} code={code} />;
        }
        if (!part) return null;
        return <TextBlock key={i} text={part} />;
      })}
    </div>
  );
}
