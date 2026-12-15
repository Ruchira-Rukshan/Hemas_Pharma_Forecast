import React, { useEffect, useState } from "react";
import T from "../theme";

const FONT_UI = "'Inter', 'IBM Plex Sans', sans-serif";
const FONT_MONO = "'JetBrains Mono', monospace";
const SHADOW_LG = "0 10px 25px -5px rgba(0, 0, 0, 0.1), 0 10px 10px -5px rgba(0, 0, 0, 0.04)";

export default function AgentModal({ itemCode, isOpen, onClose }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!isOpen || !itemCode) return;
    let isMounted = true;
    setLoading(true);
    setError(null);
    setData(null);
    setCopied(false);

    fetch(`/api/recommendation/explain/${encodeURIComponent(itemCode)}`)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}: Failed to fetch agent explanation`);
        return res.json();
      })
      .then((json) => {
        if (isMounted) {
          if (json.ok) {
            setData(json);
          } else {
            setError(json.error || "Failed to generate AI analysis");
          }
          setLoading(false);
        }
      })
      .catch((err) => {
        if (isMounted) {
          setError(err.message);
          setLoading(false);
        }
      });

    return () => {
      isMounted = false;
    };
  }, [isOpen, itemCode]);

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === "Escape" && isOpen) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleCopy = () => {
    if (data?.procurement_draft?.supplier_notice) {
      navigator.clipboard.writeText(data.procurement_draft.supplier_notice);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    }
  };

  const handleDownload = () => {
    if (!data?.procurement_draft?.supplier_notice) return;
    const blob = new Blob([data.procurement_draft.supplier_notice], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `Requisition_Notice_SKU_${itemCode}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const getPriorityColor = (p) => {
    const pr = String(p).toUpperCase();
    if (pr === "CRITICAL" || pr === "HIGH") return T.red;
    if (pr === "MEDIUM") return T.amber;
    return T.blue;
  };

  return (
    <div
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        background: "rgba(15, 23, 42, 0.6)",
        backdropFilter: "blur(6px)",
        WebkitBackdropFilter: "blur(6px)",
        zIndex: 1000,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 20,
      }}
      onClick={onClose}
    >
      <div
        style={{
          background: T.card,
          border: `1px solid ${T.borderHi}`,
          borderRadius: 20,
          boxShadow: SHADOW_LG,
          width: "100%",
          maxWidth: 720,
          maxHeight: "90vh",
          display: "flex",
          flexDirection: "column",
          overflow: "hidden",
          animation: "modalFadeIn 0.22s ease-out",
          fontFamily: FONT_UI,
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <style>{`
          @keyframes modalFadeIn {
            from { opacity: 0; transform: scale(0.96) translateY(10px); }
            to { opacity: 1; transform: scale(1) translateY(0); }
          }
        `}</style>

        {/* Modal Header */}
        <div
          style={{
            padding: "20px 24px",
            borderBottom: `1px solid ${T.border}`,
            background: `linear-gradient(135deg, ${T.surface}, ${T.panel})`,
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 16,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <div
              style={{
                width: 40,
                height: 40,
                borderRadius: 12,
                background: `linear-gradient(135deg, ${T.purple}, ${T.blue})`,
                color: "#fff",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: 20,
                boxShadow: `0 4px 12px ${T.purple}40`,
              }}
            >
              🤖
            </div>
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span
                  style={{
                    fontSize: 10.5,
                    fontFamily: FONT_MONO,
                    background: `${T.blue}14`,
                    color: T.blue,
                    border: `1px solid ${T.blue}30`,
                    padding: "2px 8px",
                    borderRadius: 6,
                    fontWeight: 800,
                  }}
                >
                  SKU {itemCode}
                </span>
                <span style={{ fontSize: 11, color: T.muted, fontWeight: 600 }}>
                  {data?.agency || "Autonomous Supply Reasoning"}
                </span>
              </div>
              <h2 style={{ margin: "4px 0 0", fontSize: 18, fontWeight: 900, color: T.text }}>
                {data?.item_name || `Product ${itemCode}`}
              </h2>
            </div>
          </div>

          <button
            onClick={onClose}
            style={{
              background: "transparent",
              border: `1px solid ${T.border}`,
              borderRadius: "50%",
              width: 32,
              height: 32,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: T.muted,
              fontSize: 15,
              cursor: "pointer",
              transition: "all 0.15s ease",
            }}
            title="Close (Esc)"
          >
            ✕
          </button>
        </div>

        {/* Modal Body */}
        <div style={{ padding: "24px", overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 20 }}>
          {loading && (
            <div style={{ padding: "40px 20px", textAlign: "center", color: T.muted }}>
              <div
                style={{
                  width: 36,
                  height: 36,
                  border: `3px solid ${T.border}`,
                  borderTopColor: T.purple,
                  borderRadius: "50%",
                  margin: "0 auto 16px",
                  animation: "spin 0.8s linear infinite",
                }}
              />
              <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
              <div style={{ fontWeight: 700, fontSize: 14, color: T.text }}>
                Synthesizing Multi-Factor Agent Intelligence...
              </div>
              <div style={{ fontSize: 12, marginTop: 4 }}>
                Evaluating stock covers, demand velocity, license validity, and buffer boundaries.
              </div>
            </div>
          )}

          {error && (
            <div
              style={{
                background: `${T.red}0D`,
                border: `1px solid ${T.red}33`,
                borderLeft: `4px solid ${T.red}`,
                borderRadius: 12,
                padding: "16px 20px",
                color: T.red,
              }}
            >
              <div style={{ fontWeight: 800, fontSize: 14 }}>Unable to Generate Agent Explanation</div>
              <div style={{ fontSize: 12.5, marginTop: 4 }}>{error}</div>
            </div>
          )}

          {data && !loading && (
            <>
              {/* Executive Status Banner */}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  background: `${getPriorityColor(data.urgency)}0C`,
                  border: `1px solid ${getPriorityColor(data.urgency)}30`,
                  borderRadius: 12,
                  padding: "12px 18px",
                  flexWrap: "wrap",
                  gap: 12,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span style={{ fontSize: 11, fontWeight: 700, color: T.muted, textTransform: "uppercase", letterSpacing: 1 }}>
                    Operational Action:
                  </span>
                  <span
                    style={{
                      fontFamily: FONT_MONO,
                      fontWeight: 900,
                      fontSize: 12.5,
                      color: getPriorityColor(data.urgency),
                      background: `${getPriorityColor(data.urgency)}1E`,
                      padding: "3px 10px",
                      borderRadius: 6,
                    }}
                  >
                    {data.action}
                  </span>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span style={{ fontSize: 11, fontWeight: 700, color: T.muted, textTransform: "uppercase", letterSpacing: 1 }}>
                    Urgency:
                  </span>
                  <span
                    style={{
                      fontWeight: 900,
                      fontSize: 12,
                      color: getPriorityColor(data.urgency),
                    }}
                  >
                    {data.urgency}
                  </span>
                </div>
              </div>

              {/* Executive Narrative */}
              <div
                style={{
                  background: T.panel,
                  border: `1px solid ${T.border}`,
                  borderRadius: 14,
                  padding: "16px 20px",
                }}
              >
                <div
                  style={{
                    fontSize: 10.5,
                    fontWeight: 800,
                    textTransform: "uppercase",
                    letterSpacing: 1.5,
                    color: T.purple,
                    marginBottom: 8,
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                  }}
                >
                  <span>◈</span> Executive Narrative
                </div>
                <p
                  style={{
                    margin: 0,
                    fontSize: 13.5,
                    lineHeight: 1.6,
                    color: T.text,
                  }}
                >
                  {data.executive_narrative}
                </p>
              </div>

              {/* Metrics Snapshot */}
              <div>
                <div
                  style={{
                    fontSize: 10.5,
                    fontWeight: 800,
                    textTransform: "uppercase",
                    letterSpacing: 1.5,
                    color: T.muted,
                    marginBottom: 10,
                  }}
                >
                  Key Supply Chain Telemetry
                </div>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))",
                    gap: 12,
                  }}
                >
                  {[
                    {
                      label: "On-Hand (No-Risk)",
                      value: Number(data.metrics_snapshot?.current_stock || 0).toLocaleString(),
                      accent: T.blue,
                    },
                    {
                      label: "Forecasted Demand",
                      value: Number(data.metrics_snapshot?.forecast_qty || 0).toLocaleString(),
                      accent: T.purple,
                    },
                    {
                      label: "Stock Cover",
                      value: `${Number(data.metrics_snapshot?.stock_cover_months || 0).toFixed(2)} mo`,
                      accent: (data.metrics_snapshot?.stock_cover_months || 0) < 1.0 ? T.red : T.green,
                    },
                    {
                      label: "Risk Score",
                      value: `${Number(data.metrics_snapshot?.risk_score || 0).toFixed(1)}/100`,
                      accent: (data.metrics_snapshot?.risk_score || 0) > 50 ? T.red : T.amber,
                    },
                    {
                      label: "Suggested Reorder",
                      value: Number(data.metrics_snapshot?.suggested_order_qty || 0).toLocaleString(),
                      accent: T.green,
                    },
                  ].map((m, idx) => (
                    <div
                      key={idx}
                      style={{
                        background: T.surface,
                        border: `1px solid ${T.border}`,
                        borderRadius: 12,
                        padding: "12px 14px",
                      }}
                    >
                      <div style={{ fontSize: 9.5, color: T.muted, fontWeight: 700, marginBottom: 4 }}>
                        {m.label}
                      </div>
                      <div
                        style={{
                          fontSize: 14,
                          fontWeight: 900,
                          color: m.accent,
                          fontFamily: FONT_MONO,
                        }}
                      >
                        {m.value}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Primary Causal Factors */}
              <div>
                <div
                  style={{
                    fontSize: 10.5,
                    fontWeight: 800,
                    textTransform: "uppercase",
                    letterSpacing: 1.5,
                    color: T.muted,
                    marginBottom: 10,
                  }}
                >
                  Causal Diagnostic Reasons
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {(data.primary_causes || []).map((cause, idx) => (
                    <div
                      key={idx}
                      style={{
                        display: "flex",
                        alignItems: "flex-start",
                        gap: 10,
                        background: T.surface,
                        border: `1px solid ${T.border}`,
                        borderRadius: 10,
                        padding: "10px 14px",
                        fontSize: 12.5,
                        color: T.text,
                      }}
                    >
                      <span style={{ color: T.amber, fontSize: 14 }}>⚠️</span>
                      <span>{cause}</span>
                    </div>
                  ))}
                </div>
              </div>

              {/* Autonomous Procurement Draft */}
              {data.procurement_draft && (
                <div
                  style={{
                    border: `1px solid ${T.teal}40`,
                    borderRadius: 14,
                    background: `${T.teal}06`,
                    padding: "16px 20px",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      marginBottom: 10,
                      flexWrap: "wrap",
                      gap: 10,
                    }}
                  >
                    <div
                      style={{
                        fontSize: 10.5,
                        fontWeight: 800,
                        textTransform: "uppercase",
                        letterSpacing: 1.5,
                        color: T.teal,
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                      }}
                    >
                      <span>📋</span> Autonomous Requisition Notice
                    </div>
                    <div style={{ display: "flex", gap: 8 }}>
                      <button
                        onClick={handleCopy}
                        style={{
                          background: copied ? T.green : T.surface,
                          border: `1px solid ${copied ? T.green : T.border}`,
                          color: copied ? "#fff" : T.text,
                          borderRadius: 8,
                          padding: "6px 14px",
                          fontSize: 11,
                          fontWeight: 800,
                          cursor: "pointer",
                          display: "inline-flex",
                          alignItems: "center",
                          gap: 6,
                          transition: "all 0.15s ease",
                        }}
                      >
                        {copied ? "✓ Copied!" : "📋 Copy Notice"}
                      </button>
                      <button
                        onClick={handleDownload}
                        style={{
                          background: T.surface,
                          border: `1px solid ${T.border}`,
                          color: T.muted,
                          borderRadius: 8,
                          padding: "6px 14px",
                          fontSize: 11,
                          fontWeight: 700,
                          cursor: "pointer",
                        }}
                      >
                        ⬇ Export (.txt)
                      </button>
                    </div>
                  </div>
                  <pre
                    style={{
                      background: T.surface,
                      border: `1px solid ${T.border}`,
                      borderRadius: 10,
                      padding: "14px 16px",
                      margin: 0,
                      fontFamily: FONT_MONO,
                      fontSize: 11,
                      lineHeight: 1.6,
                      color: T.text,
                      whiteSpace: "pre-wrap",
                      wordBreak: "break-word",
                    }}
                  >
                    {data.procurement_draft.supplier_notice}
                  </pre>
                </div>
              )}
            </>
          )}
        </div>

        {/* Modal Footer */}
        <div
          style={{
            padding: "14px 24px",
            borderTop: `1px solid ${T.border}`,
            background: T.surface,
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            fontSize: 11,
            color: T.muted,
          }}
        >
          <span>Hemas Pharma Autonomous Stockout Remediation Engine</span>
          <button
            onClick={onClose}
            style={{
              background: T.panel,
              border: `1px solid ${T.border}`,
              color: T.text,
              borderRadius: 8,
              padding: "7px 18px",
              fontWeight: 700,
              fontSize: 11.5,
              cursor: "pointer",
            }}
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}

