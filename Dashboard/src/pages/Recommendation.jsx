// src/pages/Recommendations.jsx
//
// AI Planner — UI v2, visually aligned with Insights.jsx.
// All data flow, filtering, tabs, search and pagination logic unchanged.
// v3 — AGENCY-WISE (business change 6): rows are one per AGENCY instead
//      of one per item. The planner still scores items exactly as before;
//      the backend aggregates them per agency (sums, worst-case action).
// Consumes GET /api/recommendation/results_by_agency.
//
// v4 — TWO-PANEL layout. The planner summary moved from a full-width row
//      above the actions into a left sidebar, so the situation stays in
//      view while you work the recommendations instead of scrolling away.
//
// v5 — MANUAL TRIGGER ONLY. Previously fetchResults() ran in a mount
//      useEffect, so navigating away to another page and back re-ran the
//      full planner every time (page unmounts/remounts on route change).
//      Now results only load when the user clicks "Run Planner", and the
//      last successful result is cached in a module-level variable so
//      revisiting the page shows what you already had instead of a blank
//      screen or a silent refetch. Same pattern applied to the licence
//      overview fetch.
//
// Layout:
//   1. Glass header + confidence pill + Run Planner
//   2. Two panels, side by side (they wrap to stacked on narrow screens):
//        LEFT  — Situation: Forecast Summary / Inventory Status /
//                Supply Constraints — Licences / Factor Coverage gauge
//        RIGHT — Work: action KPI strip, factor chips, segmented tabs
//                + search, paginated table (20/page)
//   3. Pending-factors footnote, full width beneath both
import React, { useEffect, useMemo, useState } from "react";
import T from "../theme";
import AgentModal from "../components/AgentModal";

const API_URL = "/api/recommendation/results_by_agency";
const LICENCE_URL = "/api/recommendation/licence_detail";
const PAGE_SIZE = 20;

/* Height of a table's scrollable body. The BODY scrolls, not the page:
   with the header pinned and the wheel captured inside this box, a long
   result set no longer drags the whole dashboard down with it. */
const TABLE_BODY_MAX_H = 460;

/* Module-level caches — live outside the component so they survive the
   component being unmounted (e.g. navigating to another page) and
   remounted (navigating back). This is NOT persisted to disk/localStorage;
   it just avoids re-fetching within the same browser tab session.
   Reset to null on a full page reload, same as before. */
let _recCache = null;   // last successful /results_by_agency payload
let _licCache = null;   // last successful /licence_detail payload

/* Licence band presentation — order and colour shared by the summary
   chips and the detail table so a band always looks the same. */
const LIC_BANDS = [
  { key: "expired",   label: "Expired",          color: T.red },
  { key: "risk_1y",   label: "< 1 yr (Risk)",    color: T.red },
  { key: "alert_18m", label: "1–1.5 yr (Alert)", color: T.amber },
  { key: "safe",      label: "> 1.5 yr (Safe)",  color: T.green },
  { key: "no_data",   label: "No Data",          color: T.muted },
];
const LIC_BAND = Object.fromEntries(LIC_BANDS.map(b => [b.key, b]));

/* ─── Helpers ────────────────────────────────────────────────── */
function toNumber(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function formatNum(v, d = 0) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return toNumber(v).toLocaleString(undefined, { maximumFractionDigits: d });
}
function fmtDec(v, d = 2) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(d);
}

/* ─── Design tokens (UI only — matches Insights.jsx) ─────────── */
const FONT_UI   = "'Inter', 'IBM Plex Sans', sans-serif";
const FONT_MONO = "'JetBrains Mono', monospace";
const SHADOW_SM = "0 1px 2px rgba(16,24,40,0.04), 0 6px 18px -12px rgba(16,24,40,0.10)";
const SHADOW_MD = "0 2px 4px rgba(16,24,40,0.05), 0 16px 40px -20px rgba(16,24,40,0.22)";
const SHADOW_LG = "0 4px 10px rgba(16,24,40,0.06), 0 34px 68px -30px rgba(16,24,40,0.30)";

const ACTION_META = {
  STOP_PROCUREMENT:     { label: "Stop Procurement",     color: T.red },
  RENEW_IMPORT_LICENCE: { label: "Renew Import Licence", color: T.amber },
  REORDER_URGENT:       { label: "Reorder Urgent",       color: T.red },
  REORDER_REVIEW:       { label: "Reorder Review",       color: T.amber },
  MONITOR:              { label: "Monitor",              color: T.blue },
  OK:                   { label: "OK",                   color: T.muted },
};
const LICENCE_ACTIONS = ["STOP_PROCUREMENT", "RENEW_IMPORT_LICENCE"];
const TABS = [
  { key: "ALL",             label: "All Actions",         accent: T.purple },
  { key: "LICENCE",         label: "Licence / Regulatory", accent: T.purple },
  { key: "REORDER_URGENT",  label: "Urgent",              accent: T.red },
  { key: "REORDER_REVIEW",  label: "Reorder Review",      accent: T.amber },
  { key: "MONITOR",         label: "Monitor",             accent: T.blue },
];
const CONFIDENCE_COLOR = { HIGH: T.green, MEDIUM: T.amber, LOW: T.red };
const PRIORITY_COLOR = (p) =>
  p === "CRITICAL" || p === "HIGH" ? T.red : p === "MEDIUM" ? T.amber : T.muted;
// 5-factor design: budget & item expiry removed by design decision
const FACTOR_LABELS = {
  cover: "Cover (No-Risk)", forecast_trust: "Forecast Trust",
  licence: "Licence", po_pipeline: "PO Pipeline",
  grn_reliability: "GRN Reliability",
};
const reasonColor = (code) => {
  if (code.startsWith("COVER_CRITICAL")) return T.red;
  if (code.includes("EXPIRED")) return T.red;
  if (code.includes("_RISK_")) return T.red;      // licence < 1 yr
  if (code.includes("_ALERT_")) return T.amber;   // licence 1–1.5 yr
  if (code.startsWith("RULE_CONFLICT")) return T.purple;
  if (code.startsWith("COVER_") || code.startsWith("UNDER_FORECAST") ||
      code.startsWith("FORECAST_")) return T.amber;
  return T.muted;
};

/* ─── Global CSS: fonts, keyframes, scrollbars ───────────────── */
const GlobalStyle = () => (
  <style>{`
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&family=IBM+Plex+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;700;800&display=swap');
    @keyframes rec-fade-up {
      from { opacity: 0; transform: translateY(10px); }
      to   { opacity: 1; transform: translateY(0); }
    }
    @keyframes rec-fade-in { from { opacity: 0; } to { opacity: 1; } }
    @keyframes rec-shimmer {
      0%   { background-position: -400px 0; }
      100% { background-position: 400px 0; }
    }
    @keyframes rec-spin { to { transform: rotate(360deg); } }
    @keyframes rec-gauge { from { stroke-dashoffset: var(--gauge-circ); } }
    @keyframes rec-pulse-dot {
      0%, 100% { opacity: 1; transform: scale(1); }
      50%      { opacity: 0.55; transform: scale(0.82); }
    }
    .rec-anim { animation: rec-fade-up 0.45s cubic-bezier(0.22,1,0.36,1) both; }
    .rec-fade { animation: rec-fade-in 0.35s ease both; }

    /* Table body scrolls on its own. overscroll-behavior:contain is the
       important bit: without it, hitting the top or bottom of the list
       hands the wheel back to the page and the whole dashboard lurches.
       With it, the wheel stays inside the box while the cursor is over
       the rows, and the page scrolls normally everywhere else. */
    .rec-tablebox { overscroll-behavior: contain; }
    .rec-tablebox thead th { position: sticky; top: 0; z-index: 2; }

    /* Panel flip */
    @keyframes rec-flip-in {
      from { opacity: 0; transform: perspective(1400px) rotateY(-12deg) scale(0.987); }
      to   { opacity: 1; transform: perspective(1400px) rotateY(0deg) scale(1); }
    }
    .rec-flip-face { animation: rec-flip-in 0.4s cubic-bezier(0.22,1,0.36,1) both; }
    @media (prefers-reduced-motion: reduce) {
      .rec-flip-face { animation: rec-fade-in 0.2s ease both; }
    }
    .rec-kpi  { transition: transform 0.22s cubic-bezier(0.22,1,0.36,1), box-shadow 0.22s ease; }
    .rec-kpi:hover { transform: translateY(-3px); box-shadow: ${SHADOW_LG}; }
    .rec-scroll::-webkit-scrollbar { height: 8px; width: 8px; }
    .rec-scroll::-webkit-scrollbar-track { background: transparent; }
    .rec-scroll::-webkit-scrollbar-thumb { background: ${T.border}; border-radius: 8px; }
    .rec-scroll::-webkit-scrollbar-thumb:hover { background: ${T.muted}66; }
    .rec-row { transition: background 0.14s ease; }
    .rec-btn { transition: transform 0.15s ease, box-shadow 0.15s ease, opacity 0.15s ease; }
    .rec-btn:not(:disabled):hover  { transform: translateY(-1px); box-shadow: ${SHADOW_MD}; }
    .rec-btn:not(:disabled):active { transform: translateY(0); }
    .rec-spinner {
      width: 13px; height: 13px; border-radius: 50%;
      border: 2px solid rgba(255,255,255,0.35); border-top-color: #fff;
      display: inline-block; animation: rec-spin 0.7s linear infinite;
      vertical-align: -2px;
    }
    .rec-skel {
      background: linear-gradient(90deg, ${T.border}55 25%, ${T.border}AA 37%, ${T.border}55 63%);
      background-size: 400px 100%;
      animation: rec-shimmer 1.3s ease infinite;
      border-radius: 6px;
    }
    .rec-live-dot { animation: rec-pulse-dot 1.8s ease infinite; }

    /* ═══ v5 visual refresh — pure CSS, no logic ═══ */
    .page-shell { position: relative; }
    .page-shell::before {
      content: ""; position: fixed; inset: 0; z-index: 0; pointer-events: none;
      background-image: radial-gradient(${T.muted}30 1px, transparent 1px);
      background-size: 24px 24px;
      -webkit-mask-image: radial-gradient(1000px 560px at 15% -5%, black, transparent 70%);
              mask-image: radial-gradient(1000px 560px at 15% -5%, black, transparent 70%);
    }
    .page-shell::after {
      content: ""; position: fixed; inset: 0; z-index: 0; pointer-events: none;
      background:
        radial-gradient(760px 380px at 108% 8%, ${T.purple}12, transparent 65%),
        radial-gradient(640px 340px at -8% 88%, ${T.red}0E, transparent 60%);
      animation: aurora-drift 18s ease-in-out infinite alternate;
    }
    .page-shell > * { position: relative; z-index: 1; }
    @keyframes aurora-drift {
      from { opacity: 0.6; transform: translate3d(0,-10px,0); }
      to   { opacity: 1;   transform: translate3d(0,12px,0); }
    }
    @keyframes hero-float {
      0%, 100% { transform: translateY(0) rotate(0deg); }
      50%      { transform: translateY(-4px) rotate(-3deg); }
    }
    .hero-icon { animation: hero-float 5.5s ease-in-out infinite; }
    .rec-kpi { border-radius: 18px !important; }
    .rec-kpi:hover {
      transform: translateY(-3px);
      border-color: ${T.purple}55 !important;
      box-shadow: 0 2px 8px rgba(16,24,40,0.06), 0 30px 60px -26px ${T.purple}4D !important;
    }
    .rec-btn { border-radius: 11px !important; }
    .rec-btn:not(:disabled):hover  { transform: translateY(-1px) scale(1.015); filter: saturate(1.12) brightness(1.03); }
    .rec-btn:not(:disabled):active { transform: translateY(0) scale(0.985); }
    .rec-row:hover td { box-shadow: inset 0 0 0 999px ${T.purple}08; }
    input::placeholder { color: ${T.muted}AA; }
    ::selection { background: ${T.purple}2E; }
  `}</style>
);

/* ─── Small building blocks (Insights v2 chrome) ─────────────── */
function GlyphIcon({ glyph, color, size = 24 }) {
  return (
    <span style={{
      width: size, height: size, borderRadius: 8, flexShrink: 0,
      display: "inline-flex", alignItems: "center", justifyContent: "center",
      fontSize: size * 0.5, color,
      background: `linear-gradient(135deg, ${color}22, ${color}0D)`,
      border: `1px solid ${color}2E`,
    }}>{glyph}</span>
  );
}

function InfoTag({ text, color }) {
  return (
    <span style={{ fontSize: 9, fontWeight: 800, letterSpacing: 0.8, textTransform: "uppercase",
      color: color || T.muted, background: (color || T.muted) + "14",
      border: `1px solid ${(color || T.muted)}2E`, borderRadius: 999, padding: "2px 8px",
      whiteSpace: "nowrap" }}>{text}</span>
  );
}

function Kpi({ label, value, color, sub, glyph, delay = 0 }) {
  const col = color || T.blue;
  return (
    <div className="rec-kpi rec-anim" style={{
      animationDelay: `${delay}ms`,
      background: T.card, border: `1px solid ${T.border}`, borderRadius: 14,
      padding: "16px 18px", flex: 1, minWidth: 140, position: "relative",
      overflow: "hidden", boxShadow: SHADOW_SM }}>
      <div style={{ position: "absolute", top: -30, right: -30, width: 110, height: 110,
        background: `radial-gradient(circle, ${col}26, transparent 70%)`, pointerEvents: "none" }} />
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
        {glyph && <GlyphIcon glyph={glyph} color={col} size={24} />}
        <span style={{ fontSize: 9.5, color: T.muted, textTransform: "uppercase",
          letterSpacing: 1.4, fontWeight: 800 }}>{label}</span>
      </div>
      <div style={{ fontSize: 22, fontWeight: 900, color: col, fontFamily: FONT_MONO,
        lineHeight: 1, letterSpacing: -0.5, fontVariantNumeric: "tabular-nums" }}>{value}</div>
      {sub && <div style={{ fontSize: 10.5, color: T.muted, marginTop: 6, fontWeight: 500 }}>{sub}</div>}
      <div style={{ position: "absolute", bottom: 0, left: 0, right: 0, height: 3,
        background: `linear-gradient(90deg, ${col}, ${col}22 70%, transparent)` }} />
    </div>
  );
}

/* Summary card: title + rows of [label, value, valueColor] */
function SummaryCard({ title, accent, glyph, rows, delay = 0 }) {
  return (
    <div className="rec-kpi rec-anim" style={{
      animationDelay: `${delay}ms`,
      background: T.card, border: `1px solid ${T.border}`, borderRadius: 14,
      padding: "16px 18px", flex: 1, minWidth: 240, position: "relative",
      overflow: "hidden", boxShadow: SHADOW_SM }}>
      <div style={{ position: "absolute", top: -30, right: -30, width: 110, height: 110,
        background: `radial-gradient(circle, ${accent}22, transparent 70%)`, pointerEvents: "none" }} />
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
        <GlyphIcon glyph={glyph} color={accent} size={24} />
        <span style={{ fontSize: 9.5, color: accent, textTransform: "uppercase",
          letterSpacing: 1.4, fontWeight: 900 }}>{title}</span>
      </div>
      {rows.map(([label, value, color]) => (
        <div key={label} style={{ display: "flex", justifyContent: "space-between",
          alignItems: "center", padding: "3.5px 0", fontSize: 11.5 }}>
          <span style={{ color: T.muted, fontWeight: 600 }}>{label}</span>
          <span style={{ fontFamily: FONT_MONO, color: color || T.text, fontWeight: 800,
            fontVariantNumeric: "tabular-nums" }}>{value}</span>
        </div>
      ))}
      <div style={{ position: "absolute", bottom: 0, left: 0, right: 0, height: 3,
        background: `linear-gradient(90deg, ${accent}, ${accent}22 70%, transparent)` }} />
    </div>
  );
}

/* Radial gauge (factor coverage) */
function Gauge({ value, color, size = 62, stroke = 6 }) {
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const frac = value == null ? 0 : Math.min(Math.max(toNumber(value), 0), 100) / 100;
  return (
    <svg width={size} height={size} style={{ transform: "rotate(-90deg)", flexShrink: 0 }}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={T.border} strokeWidth={stroke} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none"
        stroke={color} strokeWidth={stroke} strokeLinecap="round"
        strokeDasharray={circ} strokeDashoffset={circ * (1 - frac)}
        style={{ "--gauge-circ": circ, animation: "rec-gauge 0.9s cubic-bezier(0.22,1,0.36,1) both" }} />
    </svg>
  );
}

function CoverageCard({ weight, confidence, availability, delay = 0 }) {
  const col = CONFIDENCE_COLOR[confidence] || T.muted;
  const pctVal = Math.round((weight || 0) * 100);
  const liveCount = Object.values(availability).filter(Boolean).length;
  const totalCount = Object.keys(FACTOR_LABELS).length;
  return (
    <div className="rec-kpi rec-anim" style={{
      animationDelay: `${delay}ms`,
      background: T.card, border: `1px solid ${T.border}`, borderRadius: 14,
      padding: "16px 18px", flex: 1, minWidth: 200, position: "relative",
      overflow: "hidden", boxShadow: SHADOW_SM,
      display: "flex", alignItems: "center", gap: 14 }}>
      <div style={{ position: "relative", width: 62, height: 62, flexShrink: 0 }}>
        <Gauge value={pctVal} color={col} />
        <div style={{ position: "absolute", inset: 0, display: "flex",
          alignItems: "center", justifyContent: "center" }}>
          <span style={{ fontSize: 9, fontWeight: 900, color: col, fontFamily: FONT_MONO }}>{pctVal}%</span>
        </div>
      </div>
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: 9.5, color: T.muted, textTransform: "uppercase",
          letterSpacing: 1.4, fontWeight: 800, marginBottom: 5 }}>Factor Coverage</div>
        <div style={{ fontSize: 17, fontWeight: 900, fontFamily: FONT_MONO, color: col }}>{confidence}</div>
        <div style={{ fontSize: 10, color: T.muted, marginTop: 5, fontWeight: 500 }}>
          {liveCount} of {totalCount} factors live
        </div>
      </div>
      <div style={{ position: "absolute", bottom: 0, left: 0, right: 0, height: 3,
        background: `linear-gradient(90deg, ${col}, ${col}22 70%, transparent)` }} />
    </div>
  );
}

/* ─── Licence overview (flip side of Recommended Actions) ─────────
   SKU-wise breakdown behind the "Supply Constraints — Licences" card.
   The band chips are the card's own numbers; clicking one filters the
   table to exactly those SKUs. Counts come from the same rows the table
   renders, so a chip reading 317 always opens 317 rows. ─────────── */
function LicenceBandChip({ band, count, active, onClick, side }) {
  const b = LIC_BAND[band] || { label: band, color: T.muted };
  return (
    <button className="rec-btn" onClick={onClick} style={{
      background: active ? b.color + "18" : T.card,
      border: `1px solid ${active ? b.color + "66" : T.border}`,
      color: active ? b.color : T.muted,
      borderRadius: 10, padding: "7px 12px", cursor: "pointer",
      fontFamily: FONT_UI, textAlign: "left", minWidth: 116,
      display: "flex", flexDirection: "column", gap: 2 }}>
      <span style={{ fontSize: 9, fontWeight: 800, textTransform: "uppercase",
        letterSpacing: 0.8, opacity: active ? 1 : 0.85 }}>{side} · {b.label}</span>
      <span style={{ fontSize: 16, fontWeight: 900, fontFamily: FONT_MONO,
        color: active ? b.color : T.text }}>{formatNum(count)}</span>
    </button>
  );
}

function LicenceDaysCell({ days, band, expiry, bg }) {
  const b = LIC_BAND[band] || { label: band, color: T.muted };
  return (
    <td style={{ ...tdBase, background: bg, whiteSpace: "nowrap" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
        <span style={{ width: 7, height: 7, borderRadius: "50%", flexShrink: 0,
          background: b.color }} />
        <span style={{ color: b.color, fontWeight: 800, fontSize: 10.5,
          fontFamily: FONT_UI }}>{b.label}</span>
      </div>
      <div style={{ fontSize: 9.5, color: T.muted, marginTop: 3, fontFamily: FONT_MONO }}>
        {expiry
          ? <>{expiry}{days != null && <> · {days < 0
              ? `${formatNum(Math.abs(days))}d ago`
              : `in ${formatNum(days)}d`}</>}</>
          : "no licence date on file"}
      </div>
    </td>
  );
}

function SectionLabel({ children, accent }) {
  const col = accent || T.muted;
  return (
    <div style={{ fontSize: 10, color: col, textTransform: "uppercase",
      letterSpacing: 2, fontWeight: 900, marginBottom: 10, display: "flex",
      alignItems: "center", gap: 8 }}>
      <span style={{ width: 18, height: 3, borderRadius: 2, display: "inline-block",
        background: `linear-gradient(90deg, ${col}, ${col}44)` }} />
      {children}
      <span style={{ flex: 1, height: 1, background: `linear-gradient(90deg, ${T.border}, transparent)` }} />
    </div>
  );
}

function Tab({ active, onClick, children, badge, badgeColor, accent }) {
  const acc = accent || T.purple;
  return (
    <button className="rec-btn" onClick={onClick} style={{
      background: active ? T.card : "transparent",
      border: active ? `1px solid ${T.border}` : "1px solid transparent",
      boxShadow: active ? SHADOW_MD : "none",
      borderRadius: 10, padding: "9px 18px", cursor: "pointer",
      fontSize: 12.5, fontWeight: active ? 800 : 600,
      color: active ? acc : T.muted, fontFamily: FONT_UI,
      display: "flex", alignItems: "center", gap: 8 }}>
      {active && <span style={{ width: 6, height: 6, borderRadius: "50%", background: acc,
        boxShadow: `0 0 0 3px ${acc}22` }} />}
      {children}
      {badge != null && (
        <span style={{ background: (badgeColor || acc) + "1A",
          color: badgeColor || acc, border: `1px solid ${(badgeColor || acc)}30`,
          borderRadius: 999, padding: "1px 8px", fontSize: 9.5, fontWeight: 900,
          fontFamily: FONT_MONO }}>{badge}</span>
      )}
    </button>
  );
}

/* Risk score bar */
function RiskBar({ score }) {
  const color = score >= 75 ? T.red : score >= 50 ? T.amber : score >= 25 ? T.blue : T.muted;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, justifyContent: "flex-end" }}>
      <div style={{ width: 54, height: 5, background: T.border, borderRadius: 3, overflow: "hidden" }}>
        <div style={{ width: `${Math.min(toNumber(score), 100)}%`, height: "100%",
          background: `linear-gradient(90deg, ${color}CC, ${color})`, borderRadius: 3,
          transition: "width 0.4s cubic-bezier(0.22,1,0.36,1)" }} />
      </div>
      <span style={{ fontFamily: FONT_MONO, color, minWidth: 40, textAlign: "right",
        fontWeight: 900, fontSize: 11.5 }}>{toNumber(score).toFixed(1)}</span>
    </div>
  );
}

/* Licence cell: current date vs expiry, shown in months/years.
   expired -> EXP (red) · <1yr RISK (red) · 1-1.5yr ALERT (amber) ·
   >=1.5yr safe (green, still shows time left, e.g. "2.3y") */
function LicenceCell({ impDays, regDays, bg }) {
  const part = (label, days) => {
    if (days === null || days === undefined)
      return <span style={{ color: T.muted }}>{label} —</span>;
    const d = toNumber(days);
    const color = d < 0 ? T.red : d < 365 ? T.red : d < 548 ? T.amber : T.green;
    const left = d < 0 ? "EXP" : d < 365 ? `${Math.round(d / 30.44)}mo` : `${(d / 365).toFixed(1)}y`;
    return (
      <span style={{ color, fontWeight: d < 548 ? 800 : 600 }}>
        {label} {left}
      </span>
    );
  };
  return (
    <td style={{ borderBottom: `1px solid ${T.border}`, padding: "12px 14px",
      background: bg, fontFamily: FONT_MONO, fontSize: 10.5, whiteSpace: "nowrap" }}>
      {part("Imp", impDays)}
      <span style={{ color: T.muted, margin: "0 5px" }}>/</span>
      {part("Reg", regDays)}
    </td>
  );
}

function Chip({ code }) {
  const col = reasonColor(code);
  return (
    <span style={{
      display: "inline-block", padding: "2px 7px", margin: "1px 3px 1px 0",
      borderRadius: 999, fontSize: 8.5, fontFamily: FONT_MONO, fontWeight: 800,
      letterSpacing: 0.4, color: col, background: `${col}14`,
      border: `1px solid ${col}2E`, whiteSpace: "nowrap",
    }}>{code}</span>
  );
}

/* Windowed pagination (same as Insights) */
function Pagination({ page, setPage, total, pageSize = PAGE_SIZE, accent }) {
  const totalPages = Math.ceil(total / pageSize);
  if (totalPages <= 1) return null;
  const acc = accent || T.purple;
  const start = (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, total);
  const pages = [];
  const windowSize = 1;
  for (let p = 1; p <= totalPages; p++) {
    if (p === 1 || p === totalPages || (p >= page - windowSize && p <= page + windowSize)) {
      pages.push(p);
    } else if (pages[pages.length - 1] !== "…") {
      pages.push("…");
    }
  }
  const btnStyle = (active) => ({
    minWidth: 28, height: 28, padding: "0 7px",
    borderRadius: 8, border: `1px solid ${active ? acc + "55" : T.border}`,
    background: active ? acc + "18" : T.card,
    color: active ? acc : T.muted,
    fontSize: 11, fontWeight: active ? 900 : 600, fontFamily: FONT_MONO,
    cursor: "pointer", boxShadow: active ? "none" : SHADOW_SM,
  });
  return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
      marginTop: 14, flexWrap: "wrap", gap: 10 }}>
      <div style={{ fontSize: 10.5, color: T.muted }}>
        Showing <span style={{ color: T.text, fontWeight: 800 }}>{start}–{end}</span> of{" "}
        <span style={{ color: T.text, fontWeight: 800 }}>{total}</span>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
        <button className="rec-btn" onClick={() => setPage(p => Math.max(1, p - 1))}
          disabled={page === 1}
          style={{ ...btnStyle(false), cursor: page === 1 ? "not-allowed" : "pointer", opacity: page === 1 ? 0.4 : 1 }}
        >‹</button>
        {pages.map((p, i) =>
          p === "…" ? (
            <span key={`e-${i}`} style={{ color: T.muted, fontSize: 11, padding: "0 2px" }}>…</span>
          ) : (
            <button key={p} className="rec-btn" onClick={() => setPage(p)} style={btnStyle(p === page)}>{p}</button>
          )
        )}
        <button className="rec-btn" onClick={() => setPage(p => Math.min(totalPages, p + 1))}
          disabled={page === totalPages}
          style={{ ...btnStyle(false), cursor: page === totalPages ? "not-allowed" : "pointer", opacity: page === totalPages ? 0.4 : 1 }}
        >›</button>
      </div>
    </div>
  );
}

function TableSkeleton({ rows = 6 }) {
  return (
    <div style={{ padding: "8px 4px" }}>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} style={{ display: "flex", gap: 12, padding: "10px 8px",
          borderBottom: i < rows - 1 ? `1px solid ${T.border}55` : "none" }}>
          <div className="rec-skel" style={{ width: 60, height: 12 }} />
          <div className="rec-skel" style={{ width: "12%", height: 12 }} />
          <div className="rec-skel" style={{ width: "14%", height: 12 }} />
          <div className="rec-skel" style={{ width: "8%", height: 12 }} />
          <div className="rec-skel" style={{ flex: 1, height: 12 }} />
          <div className="rec-skel" style={{ width: "18%", height: 12 }} />
        </div>
      ))}
    </div>
  );
}

function EmptyState({ glyph = "◌", title, hint }) {
  return (
    <div className="rec-fade" style={{ padding: "44px 20px", textAlign: "center" }}>
      <div style={{ fontSize: 30, color: T.muted, opacity: 0.5, marginBottom: 10 }}>{glyph}</div>
      <div style={{ fontSize: 13, fontWeight: 700, color: T.text, marginBottom: 4 }}>{title}</div>
      {hint && <div style={{ fontSize: 11, color: T.muted }}>{hint}</div>}
    </div>
  );
}

/* Shared table styles */
const thStyle = {
  borderBottom: `1px solid ${T.border}`, background: T.surface, color: T.muted,
  padding: "11px 14px", textAlign: "left", fontSize: 9, fontWeight: 800,
  textTransform: "uppercase", letterSpacing: 1.1, whiteSpace: "nowrap",
  position: "sticky", top: 0, zIndex: 1,
};
const tdBase = {
  borderBottom: `1px solid ${T.border}`, padding: "12px 14px", color: T.muted,
  whiteSpace: "nowrap", fontFamily: FONT_MONO, fontSize: 11,
  fontVariantNumeric: "tabular-nums",
};

/* ═══════════════════════════════════════════════════════════════
   MAIN COMPONENT — data logic identical to previous version,
   except results are now MANUALLY TRIGGERED (see v5 note above).
════════════════════════════════════════════════════════════════ */
export default function Recommendations() {
  // Initialize from the module-level cache so a remount (nav away + back)
  // shows the last run instead of blanking. `null` until the user has
  // clicked "Run Planner" at least once in this browser session.
  const [data, setData]       = useState(_recCache);
  const [loading, setLoading] = useState(false);
  const [error, setError]     = useState("");
  const [tab, setTab]         = useState("ALL");
  const [search, setSearch]   = useState("");
  const [page, setPage]       = useState(1);

  /* ── Licence overview (flip side) ──
     `showLicence` flips ONLY the right-hand panel; the left situation
     sidebar stays put. Data is fetched lazily on first flip — it's a row
     per SKU across the whole universe, so there's no reason to pull it
     for planners who never open the view. Cached the same way as the
     main results so flipping back after navigating away doesn't refetch. */
  const [showLicence, setShowLicence]   = useState(false);
  const [licData, setLicData]           = useState(_licCache);
  const [licLoading, setLicLoading]     = useState(false);
  const [licSide, setLicSide]           = useState("import");   // "import" | "registration"
  const [licBand, setLicBand]           = useState("ALL");
  const [licSearch, setLicSearch]       = useState("");
  const [licPage, setLicPage]           = useState(1);

  /* ── Agentic AI Decision Modal State ── */
  const [modalSku, setModalSku]                 = useState(null);
  const [isModalOpen, setIsModalOpen]           = useState(false);
  const [skuSearch, setSkuSearch]               = useState("");
  const [expandedAgencies, setExpandedAgencies] = useState({});

  const toggleAgencyExpand = (agency) => {
    setExpandedAgencies(prev => ({ ...prev, [agency]: !prev[agency] }));
  };

  const handleOpenAgent = (sku) => {
    if (!sku) return;
    setModalSku(String(sku).trim().replace(".0", ""));
    setIsModalOpen(true);
  };

  const fetchResults = async () => {
    setLoading(true); setError("");
    try {
      const res = await fetch(API_URL);
      const j = await res.json();
      if (!res.ok) throw new Error(j.error || `HTTP ${res.status}`);
      setData(j);
      _recCache = j; // remember across remounts
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  };

  const fetchLicence = async () => {
    setLicLoading(true);
    try {
      const res = await fetch(LICENCE_URL);
      const j = await res.json();
      if (!res.ok) throw new Error(j.error || `HTTP ${res.status}`);
      setLicData(j);
      _licCache = j; // remember across remounts
    } catch (e) { setLicData({ rows: [], counts: null, error: e.message }); }
    finally { setLicLoading(false); }
  };

  // NOTE: no mount-time fetchResults() call anymore. Data only loads when
  // the person clicks "Run Planner". This is the actual fix for the
  // "reruns every time I switch pages" issue — that useEffect used to
  // fire on every remount of this component (i.e. every page visit).
  useEffect(() => { if (showLicence && !licData && !licLoading) fetchLicence(); }, [showLicence]);
  useEffect(() => setPage(1), [tab, search]);
  useEffect(() => setLicPage(1), [licSide, licBand, licSearch]);

  /* Licence rows filtered by the active side + band + search. The band
     key is read from whichever side is selected, so the row count always
     equals the chip the planner clicked. */
  const licRows = useMemo(() => {
    const all = (licData && licData.rows) || [];
    const bandKey = licSide === "import" ? "import_band" : "reg_band";
    let r = licBand === "ALL" ? all : all.filter(x => x[bandKey] === licBand);
    if (licSearch.trim()) {
      const q = licSearch.trim().toLowerCase();
      r = r.filter(x =>
        String(x.item_code || "").toLowerCase().includes(q) ||
        String(x.agency || "").toLowerCase().includes(q) ||
        String(x.agency_code || "").toLowerCase().includes(q));
    }
    // Soonest-expiring first — that's the queue a planner works down.
    const dayKey = licSide === "import" ? "import_days" : "reg_days";
    return [...r].sort((a, b) => {
      const av = a[dayKey], bv = b[dayKey];
      if (av == null && bv == null) return 0;
      if (av == null) return 1;          // no-data sinks to the bottom
      if (bv == null) return -1;
      return av - bv;
    });
  }, [licData, licSide, licBand, licSearch]);

  const licPageRows = licRows.slice((licPage - 1) * PAGE_SIZE, licPage * PAGE_SIZE);
  const licCounts = (licData && licData.counts && licData.counts[licSide]) || {};

  // CHANGED (agency-wise): rows are agencies; search matches agency name/code
  const rows = useMemo(() => {
    if (!data) return [];
    let r = data.recommendations || [];
    if (tab === "LICENCE") r = r.filter((x) => LICENCE_ACTIONS.includes(x.action));
    else if (tab !== "ALL") r = r.filter((x) => x.action === tab);
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      r = r.filter((x) =>
        String(x.agency).toLowerCase().includes(q) ||
        String(x.agency_code || "").toLowerCase().includes(q));
    }
    return r;
  }, [data, tab, search]);

  const totalPages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const pageRows = rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const tabCount = (key) => {
    if (!data) return 0;
    const r = data.recommendations || [];
    if (key === "ALL") return r.length;
    if (key === "LICENCE") return r.filter((x) => LICENCE_ACTIONS.includes(x.action)).length;
    return r.filter((x) => x.action === key).length;
  };

  const { summary = {}, kpis = {}, factor_coverage = {}, run_meta = {} } = data || {};
  const availability = factor_coverage.availability || {};
  const confidence = factor_coverage.confidence || "LOW";
  const f = summary.forecast || {};
  const inv = summary.inventory || {};
  const lic = summary.licences || {};
  const invStatusColor = inv.status === "LOW" ? T.red : inv.status === "WATCH" ? T.amber : T.green;
  const tabAccent = (TABS.find(t => t.key === tab) || {}).accent || T.purple;

  return (
    <div className="page-shell" style={{ minHeight: "100vh",
      background: `radial-gradient(1100px 500px at 85% -10%, ${T.purple}0E, transparent 60%),
                   radial-gradient(900px 420px at -10% 0%, ${T.blue}0C, transparent 55%),
                   ${T.bg}`,
      color: T.text, fontFamily: FONT_UI, padding: "26px 34px 40px" }}>
      <GlobalStyle />

      {/* ── Header (glass) ── */}
      <div className="rec-anim" style={{
        display: "flex", justifyContent: "space-between", alignItems: "center",
        gap: 16, flexWrap: "wrap",
        background: `linear-gradient(135deg, ${T.card}F2, ${T.card}D9)`,
        backdropFilter: "blur(10px)",
        border: `1px solid ${T.border}`, borderRadius: 16,
        boxShadow: SHADOW_MD, padding: "18px 22px", marginBottom: 22 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 15 }}>
          <div className="hero-icon" style={{ width: 44, height: 44, borderRadius: 13, flexShrink: 0,
            background: `linear-gradient(135deg, ${T.red}, ${T.purple})`,
            display: "flex", alignItems: "center", justifyContent: "center",
            fontSize: 20, color: "#fff",
            boxShadow: `0 8px 20px -8px ${T.red}AA` }}>◎</div>
          <div>
            <div style={{ fontSize: 9, color: T.red, letterSpacing: 3,
              textTransform: "uppercase", fontWeight: 900, marginBottom: 3 }}>
              AI Planner · Stockout Prevention
            </div>
            <h1 style={{ margin: 0, fontSize: 21, fontWeight: 900, letterSpacing: -0.6,
              background: `linear-gradient(90deg, ${T.text}, ${T.text}B3)`,
              WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>
              Replenishment & Risk Recommendations
            </h1>
            <div style={{ marginTop: 5, color: T.muted, fontSize: 11, display: "flex",
              alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              {data ? (
                <>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 5,
                    background: (CONFIDENCE_COLOR[confidence] || T.muted) + "14",
                    border: `1px solid ${(CONFIDENCE_COLOR[confidence] || T.muted)}30`,
                    borderRadius: 999, padding: "2px 10px", fontWeight: 700,
                    color: CONFIDENCE_COLOR[confidence] || T.muted }}>
                    <span className="rec-live-dot" style={{ width: 6, height: 6, borderRadius: "50%",
                      background: CONFIDENCE_COLOR[confidence] || T.muted, display: "inline-block" }} />
                    Confidence · {confidence} ({Math.round((factor_coverage.weight_covered || 0) * 100)}%)
                  </span>
                  <span style={{ background: T.blue + "12", border: `1px solid ${T.blue}2E`,
                    borderRadius: 999, padding: "2px 10px", fontWeight: 700, color: T.blue }}>
                    {formatNum(run_meta.n_items_scored)} SKUs scored
                  </span>
                  <span style={{ background: T.teal + "12", border: `1px solid ${T.teal}2E`,
                    borderRadius: 999, padding: "2px 10px", fontWeight: 700, color: T.teal }}>
                    {formatNum(run_meta.n_agencies)} agencies
                  </span>
                  <span style={{ background: T.purple + "12", border: `1px solid ${T.purple}2E`,
                    borderRadius: 999, padding: "2px 10px", fontWeight: 700, color: T.purple }}>
                    {formatNum(run_meta.n_recommendations)} actions
                  </span>
                </>
              ) : "Forecast · inventory · licence signals → prioritised prevention actions. Click Run Planner to load."}
            </div>
          </div>
        </div>
        <button className="rec-btn" onClick={fetchResults} disabled={loading} style={{
          background: loading ? T.subtle : `linear-gradient(135deg, ${T.red}, ${T.purple})`,
          color: loading ? T.muted : "#fff",
          border: "none", borderRadius: 10, padding: "11px 20px", fontSize: 13,
          fontWeight: 800, cursor: loading ? "not-allowed" : "pointer",
          fontFamily: FONT_UI, whiteSpace: "nowrap", flexShrink: 0,
          boxShadow: loading ? "none" : `0 8px 18px -8px ${T.red}AA`,
          display: "inline-flex", alignItems: "center", gap: 8 }}>
          {loading ? <><span className="rec-spinner" /> Running…</> : <>▶ Run Planner</>}
        </button>
      </div>

      {/* ── Error ── */}
      {error && (
        <div className="rec-fade" style={{ background: T.red + "0D", border: `1px solid ${T.red}33`,
          borderLeft: `4px solid ${T.red}`, borderRadius: 12,
          padding: "13px 18px", color: T.red, marginBottom: 18, fontSize: 13,
          display: "flex", alignItems: "center", gap: 10, boxShadow: SHADOW_SM }}>
          <span style={{ fontSize: 15 }}>⚠</span> {error}
        </div>
      )}

      {/* ══════════════════════════════════════════════════════════
          TWO-PANEL LAYOUT
            left  — the SITUATION: what the planner is looking at
                    (forecast, inventory, licences, factor coverage).
                    Reference material, so it stays visible beside the
                    work rather than pushing it down the page.
            right — the WORK: recommended actions, then the table.
          Both are flex items that wrap, so on a narrow screen the
          sidebar drops above the actions and everything stays readable.
      ═════════════════════════════════════════════════════════= */}
      <div style={{ display: "flex", gap: 16, alignItems: "flex-start", flexWrap: "wrap" }}>

      {/* ── LEFT: Planner summary ── */}
      <aside style={{ flex: "1 1 290px", maxWidth: 340, minWidth: 260 }}>
      <SectionLabel accent={T.blue}>Situation — Planner Summary</SectionLabel>
      {/* Grid, not flex: in a flex column the cards' own `flex: 1` would
          stretch them to equal heights, padding the 3-row Forecast card
          out to match the 10-row Licences card. Grid rows size to content
          and ignore the flex shorthand entirely. */}
      <div style={{ display: "grid", gap: 12, marginBottom: 22 }}>
        <SummaryCard title="Forecast Summary" accent={T.blue} glyph="◔" delay={0}
          rows={[
            ["Forecast Month", f.month ?? "—"],
            ["Forecast Qty", formatNum(f.total_forecast_qty)],
            ["Expected Growth",
              f.growth_pct == null ? "—" : `${f.growth_pct > 0 ? "+" : ""}${f.growth_pct}%`,
              f.growth_pct > 0 ? T.green : f.growth_pct < 0 ? T.red : T.text],
          ]} />
        <SummaryCard title="Inventory Status" accent={T.amber} glyph="▦" delay={40}
          rows={[
            ["Warehouse (Trade-NoRisk)", formatNum(inv.wh_no_risk)],
            ["Distributor (Trade-NoRisk)", formatNum(inv.db_no_risk)],
            ["No-Risk Stock", formatNum(inv.no_risk_stock), T.green],
            ["Median Cover (No-Risk)", inv.median_cover_months == null ? "—"
              : `${fmtDec(inv.median_cover_months)} mo`, invStatusColor],
            ["Status", inv.status ?? "—", invStatusColor],
          ]} />
        <SummaryCard title="Supply Constraints — Licences" accent={T.purple} glyph="✦" delay={80}
          rows={lic.available ? [
            ["Import Expired", formatNum(lic.import?.expired), toNumber(lic.import?.expired) > 0 ? T.red : T.text],
            ["Import < 1 yr (Risk)", formatNum(lic.import?.risk_1y), toNumber(lic.import?.risk_1y) > 0 ? T.red : T.text],
            ["Import 1–1.5 yr (Alert)", formatNum(lic.import?.alert_18m), toNumber(lic.import?.alert_18m) > 0 ? T.amber : T.text],
            ["Import > 1.5 yr (Safe)", formatNum(lic.import?.safe), T.green],
            ["Import No Data", formatNum(lic.import?.no_data), T.muted],
            ["Reg. Expired", formatNum(lic.registration?.expired), toNumber(lic.registration?.expired) > 0 ? T.red : T.text],
            ["Reg. < 1 yr (Risk)", formatNum(lic.registration?.risk_1y), toNumber(lic.registration?.risk_1y) > 0 ? T.red : T.text],
            ["Reg. 1–1.5 yr (Alert)", formatNum(lic.registration?.alert_18m), toNumber(lic.registration?.alert_18m) > 0 ? T.amber : T.text],
            ["Reg. > 1.5 yr (Safe)", formatNum(lic.registration?.safe), T.green],
            ["Reg. No Data", formatNum(lic.registration?.no_data), T.muted],
          ] : [["Licence data", "NOT COLLECTED", T.muted]]} />
        <CoverageCard weight={factor_coverage.weight_covered} confidence={confidence}
          availability={availability} delay={120} />
      </div>
      </aside>

      {/* ── RIGHT: actions + table, as its own raised panel ──
          Given a surface + border of its own (like the Forecast page's
          "SKU Detail" block) so it reads as a distinct working area
          rather than loose content floating beside the sidebar. */}
      <main style={{ flex: "1 1 620px", minWidth: 0,
        background: T.card, border: `1px solid ${T.border}`, borderRadius: 18,
        padding: "18px 20px 20px", boxShadow: SHADOW_MD,
        position: "relative", overflow: "hidden" }}>
        <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: 3,
          background: `linear-gradient(90deg, ${showLicence ? T.purple : T.red}, ${(showLicence ? T.purple : T.red)}22 60%, transparent)` }} />

      {/* Panel header + flip control */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
        gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
        <div>
          <div style={{ fontSize: 10, color: showLicence ? T.purple : T.red,
            textTransform: "uppercase", letterSpacing: 2, fontWeight: 900 }}>
            {showLicence ? "Licence Overview" : "Recommended Actions"}
          </div>
          <div style={{ fontSize: 10.5, color: T.muted, marginTop: 3 }}>
            {showLicence
              ? "SKU-wise breakdown behind the supply-constraints card"
              : "Prioritised prevention actions, agency by agency"}
          </div>
        </div>
        <button className="rec-btn" onClick={() => setShowLicence(v => !v)}
          title={showLicence ? "Back to recommended actions" : "Show the licence breakdown"}
          style={{
            background: showLicence ? T.purple : T.card,
            border: `1px solid ${showLicence ? T.purple : T.border}`,
            color: showLicence ? "#fff" : T.purple,
            borderRadius: 999, padding: "7px 15px", cursor: "pointer",
            fontSize: 10.5, fontWeight: 800, fontFamily: FONT_UI,
            display: "inline-flex", alignItems: "center", gap: 6,
            boxShadow: showLicence ? "none" : SHADOW_SM }}>
          <span style={{ fontSize: 12, lineHeight: 1 }}>⇄</span>
          {showLicence ? "Show actions" : "Licence overview"}
        </button>
      </div>

      {showLicence ? (
      /* ══════════ FLIP SIDE — LICENCE OVERVIEW ══════════ */
      <div className="rec-flip-face">
        {/* side toggle */}
        <div style={{ display: "flex", gap: 8, alignItems: "center",
          flexWrap: "wrap", marginBottom: 12 }}>
          <div style={{ display: "inline-flex", background: T.surface,
            border: `1px solid ${T.border}`, borderRadius: 999, padding: 3 }}>
            {[["import", "Import Licence"], ["registration", "Registration"]].map(([k, l]) => (
              <button key={k} className="rec-btn"
                onClick={() => { setLicSide(k); setLicBand("ALL"); }}
                style={{ border: "none", cursor: "pointer", borderRadius: 999,
                  padding: "6px 14px", fontSize: 10.5, fontWeight: 800,
                  fontFamily: FONT_UI,
                  background: licSide === k ? T.purple : "transparent",
                  color: licSide === k ? "#fff" : T.muted }}>{l}</button>
            ))}
          </div>
          <div style={{ flex: 1 }} />
          <div style={{ display: "flex", alignItems: "center", gap: 6,
            background: T.card, border: `1px solid ${T.border}`, borderRadius: 10,
            boxShadow: SHADOW_SM, padding: "4px 12px" }}>
            <span style={{ fontSize: 9, color: T.muted, fontWeight: 800,
              textTransform: "uppercase", letterSpacing: 1 }}>Search</span>
            <input value={licSearch} onChange={(e) => setLicSearch(e.target.value)}
              placeholder="SKU or agency…"
              style={{ background: "transparent", border: "none", color: T.text,
                fontSize: 12.5, fontFamily: FONT_MONO, fontWeight: 600,
                padding: "6px 4px", outline: "none", width: 150 }} />
          </div>
        </div>

        {/* band chips — the card's numbers, clickable */}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 14 }}>
          <LicenceBandChip band="ALL" side="All" count={(licData && licData.rows ? licData.rows.length : 0)}
            active={licBand === "ALL"} onClick={() => setLicBand("ALL")} />
          {LIC_BANDS.map(b => (
            <LicenceBandChip key={b.key} band={b.key}
              side={licSide === "import" ? "Import" : "Reg."}
              count={licCounts[b.key] || 0}
              active={licBand === b.key} onClick={() => setLicBand(b.key)} />
          ))}
        </div>

        {licLoading ? <TableSkeleton rows={7} />
          : !licData
          ? <EmptyState glyph="▶" title="Licence data not loaded yet"
              hint="It loads automatically the first time you open this view." />
          : (licData && licData.available === false)
          ? <EmptyState glyph="◌" title="Licence data not collected"
              hint="License.xlsx is not wired up yet, so no bands can be computed." />
          : licRows.length === 0
          ? <EmptyState glyph="✓" title="No SKUs in this band"
              hint="Try another band, or clear the search." />
          : (
          <>
            {/* BODY scrolls, header stays pinned, page stays put */}
            <div className="rec-scroll rec-tablebox" style={{ overflow: "auto",
              maxHeight: TABLE_BODY_MAX_H, borderRadius: 12, border: `1px solid ${T.border}` }}>
              <table style={{ width: "100%", borderCollapse: "collapse",
                fontFamily: FONT_MONO, fontSize: 11 }}>
                <thead>
                  <tr>{["#", "Item Code", "Agency", "Import Licence", "Registration"]
                    .map(h => <th key={h} style={thStyle}>{h}</th>)}</tr>
                </thead>
                <tbody>
                  {licPageRows.map((r, idx) => {
                    const rowNum = (licPage - 1) * PAGE_SIZE + idx + 1;
                    const bg = idx % 2 === 0 ? T.card : T.surface + "66";
                    return (
                      <tr key={`${r.item_code}-${rowNum}`} className="rec-row">
                        <td style={{ ...tdBase, background: bg, color: T.muted,
                          textAlign: "right", minWidth: 36 }}>{rowNum}</td>
                        <td style={{ ...tdBase, background: bg, color: T.blue, fontWeight: 900 }}>
                          <button
                            className="rec-btn"
                            onClick={() => handleOpenAgent(r.item_code)}
                            style={{
                              background: "transparent", border: "none", color: T.blue, fontWeight: 900,
                              cursor: "pointer", fontFamily: FONT_MONO, padding: 0, display: "inline-flex",
                              alignItems: "center", gap: 6,
                            }}
                            title="Click for Agentic AI Reasoning & Requisition"
                          >
                            <span>{r.item_code}</span>
                            <span style={{ fontSize: 10, opacity: 0.8 }}>🤖</span>
                          </button>
                        </td>
                        <td style={{ ...tdBase, background: bg, fontFamily: FONT_UI,
                          fontWeight: 700, color: T.text, minWidth: 150 }}>
                          {r.agency || <span style={{ color: T.muted, fontWeight: 400 }}>—</span>}
                          {r.agency_code && (
                            <div style={{ fontSize: 9, color: T.muted, fontWeight: 500,
                              marginTop: 2 }}>{r.agency_code}</div>
                          )}
                        </td>
                        <LicenceDaysCell days={r.import_days} band={r.import_band}
                          expiry={r.import_expiry} bg={bg} />
                        <LicenceDaysCell days={r.reg_days} band={r.reg_band}
                          expiry={r.reg_expiry} bg={bg} />
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pagination page={licPage} setPage={setLicPage} total={licRows.length} accent={T.purple} />
          </>
        )}
      </div>
      ) : (
      /* ══════════ FRONT — RECOMMENDED ACTIONS ══════════ */
      <div className="rec-flip-face">

      {/* ── Action KPI strip ── */}
      {/* auto-fit grid: five across when the panel is wide, folding to
          three/two as it narrows, without any of them dropping to a
          lonely full-width row the way flex-wrap does. */}
      <div style={{ display: "grid", gap: 12, marginBottom: 22,
        gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))" }}>
        <Kpi glyph="⊘" delay={0}   label="Stop Procurement" value={formatNum(kpis.stop_procurement)} color={T.red}    sub="Registration expired" />
        <Kpi glyph="✦" delay={30}  label="Renew Licence"    value={formatNum(kpis.renew_licence)}    color={T.amber}  sub="Import licence < 1 yr" />
        <Kpi glyph="▲" delay={60}  label="Reorder Urgent"   value={formatNum(kpis.critical)}         color={T.red}    sub="Cover critically low" />
        <Kpi glyph="◔" delay={90}  label="Reorder Review"   value={formatNum(kpis.reorder_review)}   color={T.amber}  sub="Replenishment due" />
        <Kpi glyph="◉" delay={120} label="Monitor"          value={formatNum(kpis.monitor)}          color={T.blue}   sub="Watchlist" />
      </div>

      {/* ── Factor coverage chips ── */}
      <div className="rec-anim" style={{
        background: T.card, border: `1px solid ${T.border}`, borderRadius: 12,
        padding: "10px 16px", marginBottom: 22, boxShadow: SHADOW_SM,
        display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={{ fontSize: 9.5, color: T.muted, textTransform: "uppercase",
          letterSpacing: 1.4, fontWeight: 800, marginRight: 4 }}>Factors</span>
        {Object.entries(FACTOR_LABELS).map(([key, label]) => {
          const live = !!availability[key];
          const col = live ? T.green : T.muted;
          return (
            <span key={key}
              title={live ? "Data live — contributing to scores" : "Data not collected yet — pending"}
              style={{ fontSize: 10, fontWeight: 700, padding: "3px 10px", borderRadius: 999,
                color: col, background: live ? `${col}14` : "transparent",
                border: `1px solid ${live ? `${col}40` : T.border}` }}>
              {live ? "●" : "○"} {label}
            </span>
          );
        })}
      </div>

      {/* ── Tabs (segmented) ── */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
        flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
        <div style={{ display: "inline-flex", gap: 4, padding: 5,
          background: T.surface, border: `1px solid ${T.border}`,
          borderRadius: 13, boxShadow: SHADOW_SM, flexWrap: "wrap" }}>
          {TABS.map((t) => (
            <Tab key={t.key} active={tab === t.key} onClick={() => setTab(t.key)}
              accent={t.accent} badge={tabCount(t.key)}
              badgeColor={t.key === "ALL" ? T.purple : (ACTION_META[t.key]?.color || t.accent)}>
              {t.label}
            </Tab>
          ))}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          {/* Agency search */}
          <div style={{ display: "flex", alignItems: "center", gap: 6,
            background: T.card, border: `1px solid ${T.border}`, borderRadius: 10,
            boxShadow: SHADOW_SM, padding: "4px 12px" }}>
            <span style={{ fontSize: 9, color: T.muted, fontWeight: 800,
              textTransform: "uppercase", letterSpacing: 1 }}>Agency</span>
            <input value={search} onChange={(e) => setSearch(e.target.value)}
              placeholder="Search agency…"
              style={{ background: "transparent", border: "none", color: T.text,
                fontSize: 12.5, fontFamily: FONT_MONO, fontWeight: 600,
                padding: "6px 4px", outline: "none", width: 130 }} />
          </div>

          {/* AI SKU Explainer quick action */}
          <div style={{ display: "flex", alignItems: "center", gap: 6,
            background: `${T.purple}0A`, border: `1px solid ${T.purple}44`, borderRadius: 10,
            boxShadow: SHADOW_SM, padding: "4px 10px" }}>
            <span style={{ fontSize: 13 }}>🤖</span>
            <input value={skuSearch} onChange={(e) => setSkuSearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && skuSearch.trim()) {
                  handleOpenAgent(skuSearch);
                }
              }}
              placeholder="Explain SKU (e.g. 600308)…"
              style={{ background: "transparent", border: "none", color: T.text,
                fontSize: 12, fontFamily: FONT_MONO, fontWeight: 600,
                padding: "6px 4px", outline: "none", width: 165 }} />
            <button
              className="rec-btn"
              onClick={() => skuSearch.trim() && handleOpenAgent(skuSearch)}
              style={{
                background: `linear-gradient(135deg, ${T.purple}, ${T.blue})`,
                border: "none", color: "#fff",
                borderRadius: 6, padding: "5px 10px", fontSize: 10, fontWeight: 800,
                cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4
              }}>
              ⚡ AI Explain
            </button>
          </div>
        </div>
      </div>

      {/* ── Table block ──
          No longer its own bordered card: the whole right panel is the
          card now, so nesting a second one just drew a box inside a box. */}
      <div className="rec-fade" key={tab}>

        {/* Toolbar */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
          marginBottom: 14, gap: 10, flexWrap: "wrap" }}>
          <div>
            <div style={{ fontSize: 10, color: tabAccent, textTransform: "uppercase",
              letterSpacing: 2, fontWeight: 900, marginBottom: 3 }}>
              {(TABS.find(t => t.key === tab) || {}).label} — Prevention Actions
            </div>
            <div style={{ fontSize: 10.5, color: T.muted }}>
              Gated decision logic: regulatory → licence renewal → reorder · sorted by priority & risk
            </div>
          </div>
          <span style={{ background: tabAccent + "14", border: `1px solid ${tabAccent}30`,
            color: tabAccent, borderRadius: 999, padding: "4px 12px", fontSize: 11,
            fontWeight: 900, fontFamily: FONT_MONO }}>
            {rows.length} Agencies
          </span>
        </div>

        {loading ? (
          <TableSkeleton rows={7} />
        ) : !data ? (
          <EmptyState glyph="▶" title="Planner hasn't run yet"
            hint="Click “Run Planner” above to fetch recommendations." />
        ) : rows.length === 0 ? (
          <EmptyState glyph="✓" title="No recommendations in this view"
            hint="No SKUs currently need this action." />
        ) : (
          <>
            <div className="rec-scroll rec-tablebox" style={{ overflow: "auto",
              maxHeight: TABLE_BODY_MAX_H, borderRadius: 12, border: `1px solid ${T.border}` }}>
              <table style={{ width: "100%", borderCollapse: "collapse",
                fontFamily: FONT_MONO, fontSize: 11 }}>
                <thead>
                  <tr>
                    {["#", "Agency", "Risk Score", "Action", "Priority",
                      "Cover (Mo)", "Gap Qty", "Suggested Order", "Items Flagged", "Reasons", "Agent AI"]
                      .map(h => <th key={h} style={thStyle}>{h}</th>)}
                  </tr>
                  <tr>
                    {Array.from({ length: 2 }).map((_, i) => (
                      <th key={i} style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34 }} />
                    ))}
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34, color: T.red }}>Demand-weighted</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34 }}>Worst item action</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34 }} />
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34, color: T.amber }}>No-risk stock ÷ demand</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34 }}>To target cover</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34, color: T.green }}>Sum of item orders</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34, color: T.purple }}>Of tracked items</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34 }}>Why (top item drivers)</th>
                    <th style={{ ...thStyle, fontSize: 8, padding: "3px 14px", top: 34, color: T.purple }}>Reasoning & Draft</th>
                  </tr>
                </thead>
                <tbody>
                  {pageRows.map((r, idx) => {
                    const rowNum = (page - 1) * PAGE_SIZE + idx + 1;
                    const bg = idx % 2 === 0 ? T.card : T.surface + "66";
                    const meta = ACTION_META[r.action] || ACTION_META.OK;
                    const cover = r.cover_months;
                    const coverColor =
                      cover == null ? T.muted :
                      cover < 0.5 ? T.red :
                      cover < 1 ? T.amber : T.text;
                    const isExpanded = !!expandedAgencies[r.agency];
                    const flaggedList = r.top_items || [];
                    return (
                      <React.Fragment key={`${r.agency}-${rowNum}`}>
                        <tr className="rec-row"
                          onMouseEnter={e => e.currentTarget.style.background = meta.color + "0D"}
                          onMouseLeave={e => e.currentTarget.style.background = "transparent"}>
                          <td style={{ ...tdBase, background: bg, color: T.muted, textAlign: "right", minWidth: 36 }}>{rowNum}</td>
                          {/* CHANGED (agency-wise): one row per agency */}
                          <td style={{ ...tdBase, background: bg, color: T.blue, fontWeight: 900 }}
                            title={r.agency_code ? `${r.agency} (${r.agency_code})` : r.agency}>
                            {r.agency}
                            {r.agency_code && (
                              <div style={{ fontSize: 9, color: T.muted, fontWeight: 500,
                                fontFamily: FONT_UI, marginTop: 2 }}>{r.agency_code}</div>
                            )}
                          </td>
                          <td style={{ ...tdBase, background: bg, minWidth: 120 }}>
                            <RiskBar score={r.risk_score} />
                          </td>
                          <td style={{ ...tdBase, background: bg }}>
                            <InfoTag text={meta.label} color={meta.color} />
                          </td>
                          <td style={{ ...tdBase, background: bg, color: PRIORITY_COLOR(r.priority),
                            fontWeight: r.priority === "CRITICAL" || r.priority === "HIGH" ? 900 : 600 }}>
                            {r.priority}
                          </td>
                          <td style={{ ...tdBase, background: bg, textAlign: "right",
                            color: coverColor, fontWeight: cover != null && cover < 1 ? 900 : 600 }}>
                            {cover == null ? "∞" : fmtDec(cover)}
                          </td>
                          <td style={{ ...tdBase, background: bg, textAlign: "right" }}>
                            {toNumber(r.gap_qty) > 0 ? formatNum(r.gap_qty) : <span style={{ color: T.muted }}>—</span>}
                          </td>
                          <td style={{ ...tdBase, background: bg, textAlign: "right",
                            color: r.action === "STOP_PROCUREMENT" ? T.muted
                              : toNumber(r.suggested_qty) > 0 ? T.green : T.muted,
                            fontWeight: toNumber(r.suggested_qty) > 0 ? 900 : 400 }}>
                            {r.action === "STOP_PROCUREMENT" ? "—"
                              : toNumber(r.suggested_qty) > 0 ? formatNum(r.suggested_qty) : "—"}
                          </td>
                          <td style={{ ...tdBase, background: bg, textAlign: "right" }}>
                            <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 6 }}>
                              <span style={{
                                color: toNumber(r.n_flagged_items) > 0 ? T.amber : T.muted,
                                fontWeight: toNumber(r.n_flagged_items) > 0 ? 900 : 400
                              }}>
                                {formatNum(r.n_flagged_items)} / {formatNum(r.n_items)}
                              </span>
                              {flaggedList.length > 0 && (
                                <button
                                  className="rec-btn"
                                  onClick={() => toggleAgencyExpand(r.agency)}
                                  title={isExpanded ? "Hide flagged SKUs" : "Show flagged SKUs"}
                                  style={{
                                    background: isExpanded ? `${T.purple}22` : "transparent",
                                    border: `1px solid ${isExpanded ? T.purple : T.border}`,
                                    borderRadius: 6,
                                    padding: "2px 6px",
                                    fontSize: 9.5,
                                    color: isExpanded ? T.purple : T.muted,
                                    cursor: "pointer",
                                  }}
                                >
                                  {isExpanded ? "▲" : "▼"}
                                </button>
                              )}
                            </div>
                          </td>
                          <td style={{ ...tdBase, background: bg, whiteSpace: "normal", maxWidth: 260, minWidth: 180 }}>
                            {(r.reasons || []).map((c) => <Chip key={c} code={c} />)}
                          </td>
                          <td style={{ ...tdBase, background: bg, textAlign: "center" }}>
                            {flaggedList.length > 0 ? (
                              <button
                                className="rec-btn"
                                onClick={() => handleOpenAgent(flaggedList[0].item_code)}
                                title={`Explain top priority SKU ${flaggedList[0].item_code}`}
                                style={{
                                  background: `linear-gradient(135deg, ${T.purple}14, ${T.blue}14)`,
                                  border: `1px solid ${T.purple}40`,
                                  borderRadius: 8,
                                  padding: "4px 8px",
                                  fontSize: 10,
                                  fontWeight: 800,
                                  color: T.purple,
                                  cursor: "pointer",
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 4,
                                  whiteSpace: "nowrap",
                                }}
                              >
                                <span>🤖</span> Top SKU
                              </button>
                            ) : (
                              <span style={{ color: T.muted }}>—</span>
                            )}
                          </td>
                        </tr>
                        {isExpanded && flaggedList.length > 0 && (
                          <tr key={`${r.agency}-expanded`}>
                            <td colSpan={11} style={{ padding: "14px 18px", background: `${T.panel}`, borderBottom: `2px solid ${T.borderHi}` }}>
                              <div style={{ fontSize: 10.5, fontWeight: 900, color: T.purple, textTransform: "uppercase", letterSpacing: 1.2, marginBottom: 10, display: "flex", alignItems: "center", gap: 6 }}>
                                <span>🤖</span> Flagged SKUs in {r.agency} — Autonomous Decision Support & Requisition Drafting
                              </div>
                              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(290px, 1fr))", gap: 10 }}>
                                {flaggedList.map((it) => (
                                  <div
                                    key={it.item_code}
                                    style={{
                                      background: T.card,
                                      border: `1px solid ${T.border}`,
                                      borderRadius: 10,
                                      padding: "10px 14px",
                                      display: "flex",
                                      alignItems: "center",
                                      justifyContent: "space-between",
                                      gap: 10,
                                      boxShadow: SHADOW_SM,
                                    }}
                                  >
                                    <div>
                                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                                        <span style={{ fontWeight: 900, color: T.blue, fontFamily: FONT_MONO, fontSize: 11.5 }}>
                                          SKU {it.item_code}
                                        </span>
                                        <span style={{ fontSize: 9, fontWeight: 800, color: PRIORITY_COLOR(it.priority), background: `${PRIORITY_COLOR(it.priority)}18`, padding: "1px 5px", borderRadius: 4 }}>
                                          {it.priority}
                                        </span>
                                      </div>
                                      <div style={{ fontSize: 10, color: T.muted, marginTop: 3 }}>
                                        Cover: <strong style={{ color: it.cover_months < 1 ? T.red : T.text }}>{it.cover_months != null ? `${it.cover_months} mo` : "—"}</strong> · Action: {it.action}
                                      </div>
                                    </div>
                                    <button
                                      className="rec-btn"
                                      onClick={() => handleOpenAgent(it.item_code)}
                                      style={{
                                        background: `linear-gradient(135deg, ${T.purple}, ${T.blue})`,
                                        border: "none",
                                        borderRadius: 8,
                                        padding: "6px 10px",
                                        color: "#fff",
                                        fontSize: 10,
                                        fontWeight: 800,
                                        cursor: "pointer",
                                        display: "inline-flex",
                                        alignItems: "center",
                                        gap: 4,
                                        boxShadow: "0 2px 6px rgba(124, 58, 237, 0.25)",
                                        whiteSpace: "nowrap",
                                      }}
                                    >
                                      ⚡ Explain & Draft
                                    </button>
                                  </div>
                                ))}
                              </div>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pagination page={page} setPage={setPage} total={rows.length} accent={tabAccent} />
          </>
        )}
      </div>

      </div>
      )}

      </main>
      </div>

      {/* ── Pending-factors footnote ── */}
      {(run_meta.factors_pending || []).length > 0 && (
        <div style={{ marginTop: 12, fontSize: 10.5, color: T.muted }}>
          Scores exclude pending factors:{" "}
          <span style={{ fontWeight: 700 }}>
            {(run_meta.factors_pending || []).map((k) => FACTOR_LABELS[k] || k).join(", ")}
          </span>. Confidence rises automatically as their data collection begins.
        </div>
      )}

      {/* ── Agentic AI Decision Modal ── */}
      <AgentModal itemCode={modalSku} isOpen={isModalOpen} onClose={() => setIsModalOpen(false)} />
    </div>
  );
}