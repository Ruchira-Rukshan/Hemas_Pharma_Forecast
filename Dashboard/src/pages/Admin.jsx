/*Dashboard -> src -> pages -> Admin.jsx */
// UI v2 — visual upgrade only. All handlers, state and API logic unchanged.

import { useEffect, useMemo, useState } from "react";
import T from "../theme";

const API_BASE = "/api/forecast";

const FONT_UI   = "'Inter', 'IBM Plex Sans', sans-serif";
const FONT_MONO = "'JetBrains Mono', monospace";
const SHADOW_SM = "0 1px 2px rgba(16,24,40,0.04), 0 6px 18px -12px rgba(16,24,40,0.10)";
const SHADOW_MD = "0 2px 4px rgba(16,24,40,0.05), 0 16px 40px -20px rgba(16,24,40,0.22)";
const SHADOW_LG = "0 4px 10px rgba(16,24,40,0.06), 0 34px 68px -30px rgba(16,24,40,0.30)";

function pretty(obj) {
  try { return JSON.stringify(obj, null, 2); } catch { return String(obj); }
}

const GlobalStyle = () => (
  <style>{`
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&family=IBM+Plex+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;700;800&display=swap');
    @keyframes ui-fade-up { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
    @keyframes admin-spin { to { transform: rotate(360deg); } }
    .ui-anim { animation: ui-fade-up 0.45s cubic-bezier(0.22,1,0.36,1) both; }
    .ui-card { transition: transform 0.2s cubic-bezier(0.22,1,0.36,1), box-shadow 0.2s ease; }
    .ui-card:hover { transform: translateY(-2px); box-shadow: ${SHADOW_LG}; }
    .ui-btn  { transition: transform 0.15s ease, box-shadow 0.15s ease, opacity 0.15s ease; }
    .ui-btn:not(:disabled):hover  { transform: translateY(-1px); box-shadow: ${SHADOW_MD}; }
    .ui-btn:not(:disabled):active { transform: translateY(0); }
    .ui-scroll::-webkit-scrollbar { height: 8px; width: 8px; }
    .ui-scroll::-webkit-scrollbar-track { background: transparent; }
    .ui-scroll::-webkit-scrollbar-thumb { background: ${T.border}; border-radius: 8px; }
    .ui-scroll::-webkit-scrollbar-thumb:hover { background: ${T.muted}66; }
    .admin-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
    .health-strip{display:flex;gap:10px;flex-wrap:wrap}
    @media(max-width:1000px){.admin-grid{grid-template-columns:1fr!important}}
    @media(max-width:600px){.health-strip>*{min-width:120px}}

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
        radial-gradient(760px 380px at 108% 8%, ${T.teal}12, transparent 65%),
        radial-gradient(640px 340px at -8% 88%, ${T.purple}0E, transparent 60%);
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
    .ui-card { border-radius: 18px !important; }
    .ui-card:hover {
      transform: translateY(-3px);
      border-color: ${T.teal}55 !important;
      box-shadow: 0 2px 8px rgba(16,24,40,0.06), 0 30px 60px -26px ${T.teal}4D !important;
    }
    .ui-btn { border-radius: 11px !important; }
    .ui-btn:not(:disabled):hover  { transform: translateY(-1px) scale(1.015); filter: saturate(1.12) brightness(1.03); }
    .ui-btn:not(:disabled):active { transform: translateY(0) scale(0.985); }
    input::placeholder { color: ${T.muted}AA; }
    ::selection { background: ${T.teal}2E; }
  `}</style>
);

const Spinner = ({ size = 12, color = "#fff" }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" style={{ flexShrink: 0, animation: "admin-spin 0.7s linear infinite" }}>
    <circle cx="12" cy="12" r="9" stroke={color} strokeOpacity="0.25" strokeWidth="3" />
    <path d="M12 3a9 9 0 0 1 9 9" stroke={color} strokeWidth="3" strokeLinecap="round" />
  </svg>
);

const Badge = ({ label, color }) => (
  <span style={{ background: color + "14", border: `1px solid ${color}3A`, color, borderRadius: 999, padding: "3px 10px", fontSize: 10, fontWeight: 800, textTransform: "uppercase", letterSpacing: 1 }}>{label}</span>
);

const Button = ({ children, onClick, disabled, variant = "primary", fullWidth, loading }) => {
  const styles = {
    primary: { background: `linear-gradient(135deg, ${T.blue}, ${T.blue}D9)`,   color: "#fff" },
    ghost:   { background: T.card, color: T.text, border: `1px solid ${T.borderHi}`, boxShadow: SHADOW_SM },
    danger:  { background: `linear-gradient(135deg, ${T.red}, ${T.red}D9)`,     color: "#fff" },
    amber:   { background: `linear-gradient(135deg, ${T.amber}, ${T.amber}D9)`, color: "#fff" },
    green:   { background: `linear-gradient(135deg, ${T.green}, ${T.green}D9)`, color: "#fff" },
    teal:    { background: `linear-gradient(135deg, ${T.teal}, ${T.teal}D9)`,   color: "#fff" },
  }[variant];
  const isDisabled = disabled || loading;
  const spinColor  = variant === "ghost" ? T.text : "#fff";
  return (
    <button className="ui-btn" onClick={onClick} disabled={isDisabled} style={{ ...styles, border: styles.border || "none", borderRadius: 10, padding: "9px 16px", fontWeight: 800, fontSize: 12, cursor: isDisabled ? "not-allowed" : "pointer", opacity: loading ? 0.85 : isDisabled ? 0.5 : 1, fontFamily: FONT_UI, letterSpacing: 0.3, width: fullWidth ? "100%" : undefined, display: "flex", alignItems: "center", gap: 6 }}
      onMouseDown={e => !isDisabled && (e.currentTarget.style.transform = "scale(0.98)")}
      onMouseUp={e => (e.currentTarget.style.transform = "scale(1)")}>
      {loading && <Spinner size={12} color={spinColor} />}
      {children}
    </button>
  );
};

const Panel = ({ title, subtitle, right, children, accent }) => (
  <div className="ui-anim" style={{ background: T.card, border: `1px solid ${T.border}`, borderRadius: 14, padding: "18px 20px", boxSizing: "border-box", boxShadow: SHADOW_MD, position: "relative", overflow: "hidden" }}>
    {accent && <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: 3, background: `linear-gradient(90deg, ${accent}, ${accent}22 60%, transparent)` }} />}
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 14, gap: 10 }}>
      <div>
        <div style={{ fontSize: 12.5, fontWeight: 900, color: T.text, letterSpacing: 0.2 }}>{title}</div>
        {subtitle && <div style={{ fontSize: 10, color: T.muted, marginTop: 3 }}>{subtitle}</div>}
      </div>
      {right}
    </div>
    {children}
  </div>
);

const HealthStat = ({ label, value, color }) => (
  <div className="ui-card" style={{ display: "flex", flexDirection: "column", gap: 5, padding: "12px 16px", background: T.card, border: `1px solid ${T.border}`, borderRadius: 12, flex: 1, minWidth: 110, position: "relative", overflow: "hidden", boxShadow: SHADOW_SM }}>
    <div style={{ position: "absolute", top: -24, right: -24, width: 84, height: 84,
      background: `radial-gradient(circle, ${(color || T.muted)}22, transparent 70%)`, pointerEvents: "none" }} />
    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
      <span style={{ width: 7, height: 7, borderRadius: "50%", background: color || T.border,
        boxShadow: `0 0 0 3px ${(color || T.border)}22`, flexShrink: 0 }} />
      <span style={{ fontSize: 9, color: T.muted, textTransform: "uppercase", letterSpacing: 1.5, fontWeight: 800 }}>{label}</span>
    </div>
    <div style={{ fontSize: 13.5, fontWeight: 800, color: color || T.text, fontFamily: FONT_MONO, fontVariantNumeric: "tabular-nums" }}>{value}</div>
    <div style={{ position: "absolute", bottom: 0, left: 0, right: 0, height: 2,
      background: `linear-gradient(90deg, ${color || T.border}, transparent)` }} />
  </div>
);

const OpGroup = ({ label, children }) => (
  <div style={{ marginBottom: 16 }}>
    <div style={{ fontSize: 9, color: T.muted, textTransform: "uppercase", letterSpacing: 2, fontWeight: 800, marginBottom: 8, display: "flex", alignItems: "center", gap: 8 }}>
      <div style={{ flex: 1, height: 1, background: `linear-gradient(90deg, transparent, ${T.border})` }} />{label}<div style={{ flex: 1, height: 1, background: `linear-gradient(90deg, ${T.border}, transparent)` }} />
    </div>
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{children}</div>
  </div>
);

const ProgressBanner = ({ busyKey }) => {
  const [dots, setDots] = useState(".");
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (!busyKey) return;
    setElapsed(0); setDots(".");
    const dt = setInterval(() => setDots(d => d.length >= 3 ? "." : d + "."), 500);
    const et = setInterval(() => setElapsed(e => e + 1), 1000);
    return () => { clearInterval(dt); clearInterval(et); };
  }, [busyKey]);
  if (!busyKey) return null;
  return (
    <div style={{ position: "relative", overflow: "hidden", display: "flex", alignItems: "center", gap: 12, background: `linear-gradient(135deg, ${T.amber}0A, ${T.card})`, border: `1px solid ${T.amber}3A`, borderLeft: `4px solid ${T.amber}`, borderRadius: 12, padding: "13px 18px", marginBottom: 18, boxShadow: SHADOW_MD }}>
      <style>{`@keyframes pulseRing{0%{transform:scale(0.8);opacity:0.8;}100%{transform:scale(1.8);opacity:0;}}@keyframes indeterminate{0%{left:-40%;width:40%;}60%{left:100%;width:40%;}100%{left:100%;width:40%;}}`}</style>
      <div style={{ position: "relative", width: 22, height: 22, flexShrink: 0 }}>
        <div style={{ position: "absolute", inset: 0, borderRadius: "50%", background: T.amber, animation: "pulseRing 1.3s ease-out infinite" }} />
        <div style={{ position: "absolute", inset: "5px", borderRadius: "50%", background: T.amber }} />
      </div>
      <div style={{ flex: 1 }}>
        <div style={{ fontSize: 10, fontWeight: 900, color: T.amber, textTransform: "uppercase", letterSpacing: 1.2, marginBottom: 2 }}>Processing{dots}</div>
        <div style={{ fontSize: 12, color: T.text }}><span style={{ fontWeight: 700 }}>{busyKey}</span> is running — please wait</div>
      </div>
      <div style={{ fontSize: 12, color: T.muted, fontFamily: FONT_MONO, background: T.surface, border: `1px solid ${T.border}`, borderRadius: 999, padding: "3px 10px", flexShrink: 0, fontVariantNumeric: "tabular-nums" }}>{elapsed}s</div>
      <div style={{ position: "absolute", bottom: 0, left: 0, right: 0, height: 2, overflow: "hidden" }}>
        <div style={{ position: "absolute", height: "100%", background: `linear-gradient(90deg, transparent, ${T.amber}, transparent)`, animation: "indeterminate 1.5s ease-in-out infinite" }} />
      </div>
    </div>
  );
};

const AlertItem = ({ msg, type = "warn" }) => {
  const color = type === "error" ? T.red : type === "ok" ? T.green : T.amber;
  const icon  = type === "error" ? "✕" : type === "ok" ? "✓" : "⚠";
  return (
    <div style={{ display: "flex", alignItems: "flex-start", gap: 9, padding: "9px 12px", borderRadius: 9, marginBottom: 6, background: color + "0D", border: `1px solid ${color}2E` }}>
      <span style={{ width: 18, height: 18, borderRadius: 6, flexShrink: 0, marginTop: 1,
        display: "inline-flex", alignItems: "center", justifyContent: "center",
        fontSize: 9, color, fontWeight: 900, background: color + "1A", border: `1px solid ${color}33` }}>{icon}</span>
      <span style={{ fontSize: 11, color: T.text, lineHeight: 1.55 }}>{msg}</span>
    </div>
  );
};

const Toast = ({ alert, onClose }) => {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (alert) { setVisible(false); requestAnimationFrame(() => requestAnimationFrame(() => setVisible(true))); }
  }, [alert]);
  if (!alert) return null;
  const color = alert.type === "error" ? T.red : alert.type === "success" ? T.green : T.amber;
  const icon  = alert.type === "success" ? "✅" : alert.type === "error" ? "❌" : "⏳";
  return (
    <div style={{ position: "fixed", bottom: 28, right: 28, zIndex: 9999, maxWidth: 380, minWidth: 280, background: T.card, border: `1px solid ${color}3A`, borderLeft: `4px solid ${color}`, borderRadius: 14, padding: "14px 16px 10px", boxShadow: SHADOW_LG, backdropFilter: "blur(8px)", transform: visible ? "translateY(0)" : "translateY(20px)", opacity: visible ? 1 : 0, transition: "transform 0.25s cubic-bezier(0.22,1,0.36,1), opacity 0.25s ease" }}>
      <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: 2, background: color + "33", borderRadius: "14px 14px 0 0", overflow: "hidden" }}>
        <div style={{ height: "100%", background: color, animation: "shrink 6s linear forwards" }} />
      </div>
      <style>{`@keyframes shrink { from { width: 100%; } to { width: 0%; } }`}</style>
      <div style={{ display: "flex", alignItems: "flex-start", gap: 10 }}>
        <span style={{ fontSize: 16 }}>{icon}</span>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 11, fontWeight: 900, color, textTransform: "uppercase", letterSpacing: 1, marginBottom: 4 }}>
            {alert.type === "success" ? "Success" : alert.type === "error" ? "Error" : "Notice"}
          </div>
          <div style={{ fontSize: 12, color: T.text, lineHeight: 1.4 }}>{alert.msg}</div>
        </div>
        <button onClick={onClose} style={{ background: "none", border: "none", color: T.muted, cursor: "pointer", fontSize: 14, padding: 0 }}>✕</button>
      </div>
    </div>
  );
};

export default function Admin() {
  const [health, setHealth]   = useState(null);
  const [busyKey, setBusyKey] = useState(null);
  const [log, setLog]         = useState("");
  const [alert, setAlert]     = useState(null);

  const artifactSummary = health?.artifact_summary || {};
  const modelsLoaded    = useMemo(() => (artifactSummary.long_models_loaded?.length ?? 0) > 0 || (artifactSummary.medium_models_loaded?.length ?? 0) > 0 || (artifactSummary.short_rules_loaded?.length ?? 0) > 0, [artifactSummary]);
  const gruLoaded       = useMemo(() => artifactSummary.gru_long_loaded === true, [artifactSummary]);
  const championLoaded  = useMemo(() => artifactSummary.champion_long_loaded === true && artifactSummary.champion_medium_loaded === true, [artifactSummary]);
  const statusColor     = useMemo(() => { if (!health) return T.muted; return health.status === "HEALTHY" ? T.green : T.red; }, [health]);

  const systemAlerts = useMemo(() => {
    if (!health) return [];
    const alerts = [];
    if (!modelsLoaded)   alerts.push({ msg: "Model artifacts not loaded — predictions may be unavailable", type: "error" });
    if (health.prediction_status && health.prediction_status !== "OK") alerts.push({ msg: `Prediction status: ${health.prediction_status}`, type: "warn" });
    if (!gruLoaded)      alerts.push({ msg: "GRU model unavailable — fallback routing may be active", type: "warn" });
    if (!championLoaded) alerts.push({ msg: "Champion maps not fully loaded — routing may default", type: "warn" });
    if ((health.rows ?? 0) === 0) alerts.push({ msg: "No processed data rows found — run data processing first", type: "error" });
    if (alerts.length === 0) alerts.push({ msg: "All systems operational", type: "ok" });
    return alerts;
  }, [health, modelsLoaded, gruLoaded, championLoaded]);

  const appendLog = (title, payload) => { const stamp = new Date().toLocaleString(); setLog(prev => `[${stamp}] ${title}\n${pretty(payload)}\n\n` + prev); };

  const call = async (key, path, options = {}) => {
    setBusyKey(key); setAlert(null);
    try {
      const res  = await fetch(`${API_BASE}${path}`, { headers: { "Content-Type": "application/json" }, ...options });
      const data = await res.json().catch(() => ({}));
      if (res.status === 429) { const days = data?.days_remaining ?? "?"; const last = data?.last_trained || data?.last_retuned || ""; setAlert({ type: "info", msg: `${data?.error || "Action blocked"} — ${data?.cooldown || "cooldown"}. Try again in ${days} day(s).${last ? ` Last: ${last}` : ""}` }); appendLog(`${key} ⏳ (${res.status})`, data); return { ok: false, status: res.status, data }; }
      if (!res.ok) { setAlert({ type: "error", msg: data?.error || `${key} failed (${res.status})` }); appendLog(`${key} ❌ (${res.status})`, data); return { ok: false, status: res.status, data }; }
      setAlert({ type: "success", msg: data?.message || `${key} completed successfully` }); appendLog(`${key} ✅`, data); return { ok: true, status: res.status, data };
    } catch (e) { const err = { error: String(e) }; setAlert({ type: "error", msg: "Network error: backend not reachable." }); appendLog(`${key} ❌ (network)`, err); return { ok: false, status: 0, data: err }; }
    finally { setBusyKey(null); }
  };

  const loadHealthSilently = async () => { try { const res = await fetch(`${API_BASE}/health`, { method: "GET" }); const data = await res.json().catch(() => ({})); if (res.ok) setHealth(data); } catch {} };
  const refreshHealth = async () => { const out = await call("Health Check", "/health", { method: "GET" }); if (out.ok) setHealth(out.data); };

  useEffect(() => { refreshHealth(); }, []);
  useEffect(() => { if (!alert) return; const t = setTimeout(() => setAlert(null), 6000); return () => clearTimeout(t); }, [alert]);

  const isBusy = !!busyKey;
  const handleFutureAction = (label) => { setAlert({ type: "info", msg: `${label} is planned for the next backend phase and is not available yet.` }); appendLog(`${label} ⏳ (planned)`, { message: "Not implemented in backend yet." }); };

  return (
    <div className="page-shell" style={{ minHeight: "100vh",
      background: `radial-gradient(1100px 500px at 85% -10%, ${T.teal}0E, transparent 60%),
                   radial-gradient(900px 420px at -10% 0%, ${T.purple}0C, transparent 55%),
                   ${T.bg}`,
      color: T.text, fontFamily: FONT_UI, padding: "26px 34px 40px" }}>
      <GlobalStyle />

      {/* ── Header (glass) ── */}
      <div className="ui-anim" style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
        gap: 12, flexWrap: "wrap",
        background: `linear-gradient(135deg, ${T.card}F2, ${T.card}D9)`,
        backdropFilter: "blur(10px)",
        border: `1px solid ${T.border}`, borderRadius: 16,
        boxShadow: SHADOW_MD, padding: "18px 22px", marginBottom: 22 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 15 }}>
          <div className="hero-icon" style={{ width: 44, height: 44, background: `linear-gradient(135deg, ${T.purple}, ${T.teal})`, borderRadius: 13, display: "flex", alignItems: "center", justifyContent: "center", fontSize: 20, color: "#fff", boxShadow: `0 8px 20px -8px ${T.purple}AA` }}>⚙</div>
          <div>
            <div style={{ fontSize: 9, color: T.purple, letterSpacing: 3, textTransform: "uppercase", fontWeight: 900, marginBottom: 3 }}>System Admin</div>
            <h1 style={{ margin: 0, fontSize: 21, fontWeight: 900, letterSpacing: -0.5,
              background: `linear-gradient(90deg, ${T.text}, ${T.text}B3)`,
              WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>Forecast Control Center</h1>
            <div style={{ fontSize: 10, color: T.muted, marginTop: 3 }}>Forecast Operations &amp; Model Governance</div>
          </div>
        </div>
        <Button variant="ghost" onClick={refreshHealth} disabled={isBusy} loading={busyKey === "Health Check"}>↻ Refresh Health</Button>
      </div>

      <ProgressBanner busyKey={busyKey} />

      <div style={{ marginBottom: 22 }}>
        <div style={{ fontSize: 10, color: T.muted, textTransform: "uppercase", letterSpacing: 2, fontWeight: 900, marginBottom: 10, display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ width: 18, height: 3, borderRadius: 2, display: "inline-block", background: `linear-gradient(90deg, ${T.teal}, ${T.teal}44)` }} />
          System Status
          <span style={{ flex: 1, height: 1, background: `linear-gradient(90deg, ${T.border}, transparent)` }} />
        </div>
        <div className="health-strip">
          <HealthStat label="Status"        value={health?.status ?? "—"}                              color={statusColor} />
          <HealthStat label="Prediction"    value={health?.prediction_status ?? "—"}                   color={health?.prediction_status === "OK" ? T.green : T.amber} />
          <HealthStat label="Data Rows"     value={health?.rows?.toLocaleString() ?? "—"}              color={T.blue} />
          <HealthStat label="SKU Count"     value={health?.unique_skus?.toLocaleString() ?? "—"}       color={T.teal} />
          <HealthStat label="Models Loaded" value={modelsLoaded ? "Yes ✅" : "No ❌"}                  color={modelsLoaded ? T.green : T.red} />
          <HealthStat label="GRU Loaded"    value={gruLoaded ? "Yes ✅" : "No ❌"}                     color={gruLoaded ? T.green : T.amber} />
          <HealthStat label="Champion Map"  value={championLoaded ? "Yes ✅" : "No ❌"}                color={championLoaded ? T.green : T.amber} />
          <HealthStat label="Last Export"   value={health?.file_status?.forecast_latest?.modified_at ?? "—"} color={health?.file_status?.forecast_latest?.exists ? T.purple : T.muted} />
        </div>
      </div>

      <div className="admin-grid">
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <Panel title="Data Operations" subtitle="Load raw sources → process → reload into memory" accent={T.green}>
            <OpGroup label="Input Data">
              <Button variant="green" disabled={isBusy} loading={busyKey === "Process Actual Raw"} onClick={async () => { await call("Process Actual Raw", "/process_actual_raw", { method: "POST", body: JSON.stringify({}) }); await loadHealthSilently(); }}>▶ Load Month-End Data</Button>
              <Button variant="green" disabled={isBusy} loading={busyKey === "Process Live Raw"} onClick={async () => { await call("Process Live Raw", "/process_live_raw", { method: "POST", body: JSON.stringify({}) }); await loadHealthSilently(); }}>▶ Load Snapshot Data</Button>
            </OpGroup>
            <OpGroup label="Runtime">
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Process Updated Data")}>⚙ Process Updated Data</Button>
              <Button variant="ghost" disabled={isBusy} loading={busyKey === "Reload Data"} onClick={async () => { await call("Reload Data", "/reload_data", { method: "POST", body: JSON.stringify({}) }); await loadHealthSilently(); }}>↺ Reload Runtime Data</Button>
            </OpGroup>
            <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.7, background: T.subtle, border: `1px solid ${T.border}`, borderRadius: 10, padding: "10px 14px" }}>
              <div><span style={{ color: T.text, fontWeight: 700 }}>Month-End</span> → actual historical data for retraining.</div>
              <div><span style={{ color: T.text, fontWeight: 700 }}>Snapshot</span> → latest operational update for daily use.</div>
              <div><span style={{ color: T.text, fontWeight: 700 }}>Reload Runtime</span> → makes processed file active in memory.</div>
            </div>
          </Panel>

          <Panel title="Model Operations" subtitle="Current runtime loading active — training lifecycle kept visible for next phase" accent={T.amber} right={<Badge label="Cooldown Protected" color={T.amber} />}>
            <OpGroup label="Current Package">
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Load Models")}>⬇ Load Models</Button>
              <Button variant="ghost" disabled={isBusy} loading={busyKey === "Reload Model"} onClick={async () => { await call("Reload Model", "/reload_model", { method: "POST", body: JSON.stringify({}) }); await loadHealthSilently(); }}>↺ Reload Models</Button>
            </OpGroup>
            <OpGroup label="Monthly Lifecycle">
              <Button variant="primary" disabled={true} onClick={() => handleFutureAction("Retrain Models")}>⟳ Retrain</Button>
              <Button variant="amber"   disabled={isBusy} onClick={() => handleFutureAction("Retune Models")}>⚡ Retune</Button>
              <Button variant="ghost"   disabled={true} onClick={() => handleFutureAction("Prune Models")}>✂ Prune</Button>
            </OpGroup>
            <OpGroup label="Deployment Preparation">
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Generate Champion Map")}>🏆 Generate Champion Map</Button>
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Prepare Deploy Artifacts")}>📦 Prepare Deploy Artifacts</Button>
            </OpGroup>
            <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.7, background: T.subtle, border: `1px solid ${T.border}`, borderRadius: 10, padding: "10px 14px" }}>
              💡 Monthly flow: <span style={{ color: T.text, fontWeight: 700 }}>Load Month-End → Retrain → Retune → Prune → Champion Map → Deploy → Reload</span>
            </div>
          </Panel>

          <Panel title="Forecast Operations" subtitle="Publish the latest Net Sales forecast (Forecast_Net) to all pages" accent={T.teal}>
            <OpGroup label="Generate / Export">
              {/* Net_Sales_Qty forecast from Forecast_Net (run `python -m Forecast_Net.run_forecast production` first) */}
              <Button variant="teal" disabled={isBusy} loading={busyKey === "Publish Net Sales Forecast"} onClick={async () => { await call("Publish Net Sales Forecast", "/publish_net", { method: "POST", body: JSON.stringify({ backfill_months: 6 }) }); await loadHealthSilently(); }}>📊 Publish Net Sales Forecast</Button>
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Download Forecast File")}>⬇ Export Forecast File</Button>
              {/* Old-model exports retired: they would overwrite the Net_Sales_Qty forecast */}
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Generate Horizon Forecast")}>📈 Old-model export (retired)</Button>
            </OpGroup>
            <OpGroup label="Refresh">
              <Button variant="ghost" disabled={true} onClick={() => handleFutureAction("Refresh Forecasted SKU List")}>↺ Refresh Forecasted SKU List</Button>
            </OpGroup>
            <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.7, background: T.subtle, border: `1px solid ${T.border}`, borderRadius: 10, padding: "10px 14px" }}>
              {health?.file_status?.forecast_latest?.modified_at ? <><span style={{ color: T.text, fontWeight: 700 }}>Last export:</span> {health.file_status.forecast_latest.modified_at}</> : "No forecast file generated yet. Run Generate Forecast File to create the latest forecast output."}
            </div>
          </Panel>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <Panel title="Alerts &amp; Exceptions" subtitle="Live system status warnings" accent={T.red}>
            <div>
              {systemAlerts.map((a, i) => <AlertItem key={i} msg={a.msg} type={a.type} />)}
              {!health && <div style={{ fontSize: 11, color: T.muted }}>Loading system status…</div>}
            </div>
          </Panel>
          <Panel title="Operation Log" subtitle="Latest actions — newest on top" accent={T.blue} right={<Button variant="ghost" disabled={!log || isBusy} onClick={() => setLog("")}>Clear</Button>}>
            <pre className="ui-scroll" style={{ background: T.surface, border: `1px solid ${T.border}`, borderRadius: 12, padding: "14px 16px", color: T.text, fontSize: 11, overflow: "auto", minHeight: 340, maxHeight: 560, lineHeight: 1.6, fontFamily: FONT_MONO, whiteSpace: "pre-wrap", boxSizing: "border-box" }}>
              {log || <span style={{ color: T.muted }}>No actions yet. Click a button to test endpoints.</span>}
            </pre>
          </Panel>
        </div>
      </div>

      <Toast alert={alert} onClose={() => setAlert(null)} />
    </div>
  );
}