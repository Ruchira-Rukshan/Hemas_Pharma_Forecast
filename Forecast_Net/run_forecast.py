"""Net_Sales_Qty forecasting runner.

  dev         choose model config + blend weights on origins 2025-07..2026-06,
              scored only on actuals <= 2026-07. Freezes selected_config.json.
  final       ONE honest check: train <= 2026-07 with the frozen config, score Aug..Oct.
  production  train on all closed months, forecast the next 6 months (728 x 6).
  score       score an earlier production run against months that have since closed.
  compare     score another forecast file (e.g. the retrained legacy pipeline) against the
              latest final-check run on exactly the same SKU-months.

Examples (from the project root):
  python -m Forecast_Net.run_forecast dev
  python -m Forecast_Net.run_forecast final
  python -m Forecast_Net.run_forecast production
  python -m Forecast_Net.run_forecast score --origin 202610
  python -m Forecast_Net.run_forecast compare --other artifacts/forecasts/.../forecast_horizon_202607.csv
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import lightgbm
import numpy as np
import pandas as pd

from . import config as C
from .data_prep import actuals_for, prepare_history, sha256_file, ym_label
from .model import (add_classes_and_intervals, add_cold_start, apply_status_rule, build_features,
                    forecast_origin, score, wape)


# ---------------------------------------------------------------- helpers ---
def _now():
    return datetime.now(timezone.utc)


def _new_run_dir(kind: str, origin: int) -> Path:
    run_id = f"{kind}_{origin}_{_now():%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:6]}"
    d = C.OUTPUT_ROOT / kind / run_id
    d.mkdir(parents=True, exist_ok=False)          # never overwrite a run
    return d


def _atomic_json(path: Path, obj: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str))
    try:
        os.replace(tmp, path)
    except OSError:                 # some mounted stores (e.g. Databricks Volumes) cannot rename over a file
        path.write_text(tmp.read_text())
        tmp.unlink(missing_ok=True)


def _env():
    return {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
            "lightgbm": lightgbm.__version__}


def _load_selected() -> dict:
    if not C.SELECTED_CONFIG.exists():
        sys.exit("No selected_config.json yet. Run:  python -m Forecast_Net.run_forecast dev")
    sel = json.loads(C.SELECTED_CONFIG.read_text())
    if sel.get("target_col") != C.TARGET_COL:
        sys.exit(f"selected_config was built for {sel.get('target_col')}, current target is {C.TARGET_COL}. Re-run dev.")
    sel["blend"] = {int(k): v for k, v in sel["blend"].items()}
    return sel


def _finalize(run_dir: Path, fc: pd.DataFrame, manifest: dict, name: str):
    path = run_dir / name
    fc.drop(columns=["h"], errors="ignore").to_csv(path, index=False)
    manifest["forecast_file"] = name
    manifest["forecast_sha256"] = sha256_file(path)
    manifest["completed_at_utc"] = _now().isoformat()
    _atomic_json(run_dir / "manifest.json", manifest)


def _check_output(fc: pd.DataFrame, focus: list[int], horizons) -> None:
    exp = len(focus) * len(horizons)
    if len(fc) != exp or fc["ItemCode"].nunique() != len(focus):
        raise RuntimeError(f"expected {exp} rows for {len(focus)} SKUs, got {len(fc)} / {fc['ItemCode'].nunique()}")
    if fc.duplicated(["ItemCode", "Horizon"]).any():
        raise RuntimeError("duplicate SKU x horizon rows")
    if (~np.isfinite(fc["Forecast_Qty"])).any() or (fc["Forecast_Qty"] < 0).any():
        raise RuntimeError("non-finite or negative forecasts")


# ---------------------------------------------------------------- demand ----
_SUPPLY_CACHE: dict = {}


def _supply(system_flags: bool = False):
    """supply_monthly.csv. With system_flags=True (production, score) the stock-out system's
    data/stockout_flags_monthly.csv overrides the cover-rule flag where it has a row
    (Forecast_Net/stockout_link.py). dev / final keep the cover rule so validated results reproduce."""
    path = C.DATA_DIR / "supply_monthly.csv"
    if not path.exists():
        print("[demand] data/supply_monthly.csv not found - run `python -m Forecast_Net.build_supply`; "
              "Demand_Qty skipped")
        return None
    if system_flags not in _SUPPLY_CACHE:
        sup = pd.read_csv(path)
        if system_flags:
            from .stockout_link import apply_flags, flags_summary, load_flags
            sup = apply_flags(sup, load_flags())
            s = flags_summary(sup)
            if s["source"] == "stockout_system":
                print(f"[stockout-link] stock-out flags: {s['rows_from_stockout_system']} SKU-months from the "
                      f"stock-out system, {s['rows_from_cover_rule']} from the cover rule")
        _SUPPLY_CACHE[system_flags] = sup
    return _SUPPLY_CACHE[system_flags]


def _add_demand(fc, h, origin, sel, system_flags: bool = False):
    """Demand forecast = frozen model trained WITHOUT stock-out target months (dev-tested)."""
    dm = sel.get("demand_model")
    supply = _supply(system_flags)
    if not dm or supply is None:
        return fc
    from .model import add_supply_features
    feat = add_supply_features(build_features(h), supply)
    cfg = dict(sel["config"], clean_stockout_targets=True)
    d = forecast_origin(feat, origin, cfg, C.HORIZONS, sel["blend"])
    d = d[["ItemCode", "h", "Forecast_Qty", "AI_Forecast_Qty"]].rename(
        columns={"Forecast_Qty": "Demand_Qty", "AI_Forecast_Qty": "Demand_AI_Qty"})
    out = fc.merge(d, on=["ItemCode", "h"], how="left")
    cold = out.Used_Model == "COLD_START"
    out.loc[cold, ["Demand_Qty", "Demand_AI_Qty"]] = [0.0, np.nan]
    out["Demand_Qty"] = out["Demand_Qty"].fillna(out["Forecast_Qty"])
    out["Demand_minus_Sales_Qty"] = (out["Demand_Qty"] - out["Forecast_Qty"]).round(2)
    return out


# ------------------------------------------------------------------- dev ----
def run_dev(args):
    cutoff = C.FINAL_CHECK_CUTOFF            # dev must never see Aug..Oct 2026
    h, focus, info = prepare_history(cutoff, today=args.today)
    feat = build_features(h)
    actual = h[["ItemCode", "YM", "y"]].rename(columns={"y": "actual"})
    origins = [o for o in C.DEV_ORIGINS if o < cutoff]
    print(f"[dev] target={C.TARGET_COL} cutoff={cutoff} origins={origins[0]}..{origins[-1]}")

    all_scores, all_fc = [], []
    for name, cfg in C.CANDIDATES.items():
        for o in origins:
            hz = [k for k in C.HORIZONS if _add(o, k) <= cutoff]
            fc = forecast_origin(feat, o, cfg, hz)
            fc["Config"] = name
            all_fc.append(fc)
            s = score(fc, actual)
            s["Config"] = name
            all_scores.append(s)
            ai = s[s.Method == "AI_only"]
            print(f"  {name} origin {o}: AI WAPE " + ", ".join(f"{r.Horizon}={r.WAPE:.1f}" for r in ai.itertuples()))
    sc = pd.concat(all_scores, ignore_index=True)
    fcs = pd.concat(all_fc, ignore_index=True)

    ai = sc[sc.Method == "AI_only"]
    by_cfg = ai.groupby("Config").WAPE.mean().sort_values()
    best = by_cfg.index[0]
    print("\n[dev] mean AI WAPE by config:", by_cfg.round(2).to_dict(), "-> chosen:", best)

    # blend weight per horizon, chosen on dev origins for the winning config only
    f = fcs[fcs.Config == best].merge(actual, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
    blend, blend_table = {}, []
    for k in C.HORIZONS:
        g = f[f.h == k]
        res = {}
        for w in C.BLEND_WEIGHTS:
            p = w * g.AI_Forecast_Qty + (1 - w) * g.Origin_MA3_Qty
            res[w] = np.mean([wape(x.actual, p[x.index]) for _, x in g.groupby("Origin_YM")])
        res["MA3"] = np.mean([wape(x.actual, x.Origin_MA3_Qty) for _, x in g.groupby("Origin_YM")])
        res["MA6"] = np.mean([wape(x.actual, x.Origin_MA6_Qty) for _, x in g.groupby("Origin_YM")])
        wbest = min(C.BLEND_WEIGHTS, key=lambda w: res[w])
        blend[k] = wbest
        blend_table.append({"horizon": f"M+{k}", "n_origins": int(g.Origin_YM.nunique()),
                            **{f"w={w}": round(res[w], 2) for w in C.BLEND_WEIGHTS},
                            "MA3": round(res["MA3"], 2), "MA6": round(res["MA6"], 2), "chosen_w": wbest})
    bt = pd.DataFrame(blend_table)
    print("\n[dev] mean WAPE per horizon (dev origins):\n" + bt.to_string(index=False))

    run_dir = _new_run_dir("dev", cutoff)
    sc.to_csv(run_dir / "dev_scores.csv", index=False)
    bt.to_csv(run_dir / "dev_blend_selection.csv", index=False)
    sel = {"target_col": C.TARGET_COL, "config_name": best, "config": C.CANDIDATES[best],
           "blend": {str(k): v for k, v in blend.items()}, "dev_cutoff": cutoff, "dev_origins": origins,
           "dev_mean_ai_wape_by_config": by_cfg.round(3).to_dict(), "dev_run": str(run_dir),
           "created_at_utc": _now().isoformat(), "data": info, "env": _env()}
    _atomic_json(run_dir / "manifest.json", sel)
    _atomic_json(C.SELECTED_CONFIG, sel)
    print(f"\n[dev] frozen -> {C.SELECTED_CONFIG}")


def _add(ym: int, k: int) -> int:
    t = (ym // 100) * 12 + ym % 100 - 1 + k
    return (t // 12) * 100 + t % 12 + 1


# ----------------------------------------------------------------- final ----
def run_final(args):
    sel = _load_selected()
    cutoff = C.FINAL_CHECK_CUTOFF
    if sel["dev_cutoff"] > cutoff:
        sys.exit("selected_config was tuned on data after the final-check cutoff - holdout is contaminated.")
    h, focus, info = prepare_history(cutoff, today=args.today)
    fc = forecast_origin(build_features(h), cutoff, sel["config"], C.HORIZONS, sel["blend"])
    fc = add_cold_start(fc, focus, cutoff)
    fc = add_classes_and_intervals(fc, h, cutoff, sel)
    fc = _add_demand(fc, h, cutoff, sel)
    from .reliability import add_reliability
    fc = add_reliability(fc, h, cutoff, _supply())          # no status: not as-of for a past origin
    _check_output(fc, focus, C.HORIZONS)
    act = actuals_for([_add(cutoff, k) for k in C.HORIZONS], today=args.today)   # opened only now
    sc = score(fc, act)
    dem = None
    if "Demand_Qty" in fc:
        sup = _supply()[["ItemCode", "Time_Index", "Hindsight_StockOut_Flag"]]
        m = fc[fc.Used_Model != "COLD_START"].merge(act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"]) \
              .merge(sup, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "Time_Index"], how="left")
        rows = []
        for (hz, mo), g in m.groupby(["Horizon", "Forecast_Month"]):
            nrm = g[g.Hindsight_StockOut_Flag != 1]
            rows.append({"Horizon": hz, "Forecast_Month": mo,
                         "Sales_model_all": round(wape(g.actual, g.Forecast_Qty), 2),
                         "Demand_model_all": round(wape(g.actual, g.Demand_Qty), 2),
                         "Sales_model_normal_stock": round(wape(nrm.actual, nrm.Forecast_Qty), 2),
                         "Demand_model_normal_stock": round(wape(nrm.actual, nrm.Demand_Qty), 2),
                         "Normal_stock_share": round(len(nrm) / len(g), 3)})
        dem = pd.DataFrame(rows)
    cov = None
    if "Lower_80" in fc:
        m = fc.merge(act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
        m = m[m.Used_Model != "COLD_START"]
        inside = (m.actual >= m.Lower_80) & (m.actual <= m.Upper_80)
        cov = inside.groupby(m.Horizon).mean().round(4)

    log = C.OUTPUT_ROOT / "final_check_log.csv"
    prior = pd.read_csv(log) if log.exists() else pd.DataFrame()
    n_prev = int((prior.get("selected_config_created", pd.Series(dtype=str)) == sel["created_at_utc"]).sum())
    run_dir = _new_run_dir("final", cutoff)
    sc.to_csv(run_dir / "final_scores.csv", index=False)
    if cov is not None:
        cov.rename("Coverage_80").to_csv(run_dir / "final_interval_coverage.csv")
    if dem is not None:
        dem.to_csv(run_dir / "final_demand_scores.csv", index=False)
    man = {"mode": "final", "interval_coverage_80": None if cov is None else cov.to_dict(), "origin": cutoff, "target_col": C.TARGET_COL, "selected_config": sel,
           "data": info, "env": _env(), "previous_final_runs_with_this_config": n_prev}
    _finalize(run_dir, fc, man, f"forecast_horizon_{cutoff}.csv")
    row = pd.DataFrame([{"run": run_dir.name, "selected_config_created": sel["created_at_utc"],
                         "at_utc": _now().isoformat()}])
    pd.concat([prior, row]).to_csv(log, index=False)

    piv = sc.pivot_table(index=["Horizon", "Forecast_Month"], columns="Method", values="WAPE")
    print(f"[final] train <= {ym_label(cutoff)}, frozen config {sel['config_name']}, blend {sel['blend']}")
    print(piv[["Forecast", "AI_only", "MA3", "MA6"]].round(2).to_string())
    from .data_prep import active_skus
    _act = active_skus()
    _m = fc[(fc.Used_Model != "COLD_START") & fc.ItemCode.isin(_act)].merge(
        act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
    _ac = _m.groupby("Horizon").apply(lambda g: round(wape(g.actual, g.Forecast_Qty), 2), include_groups=False)
    _ac.rename("Active_SKUs_WAPE").to_csv(run_dir / "final_scores_active_only.csv")
    print("\n[final] ACTIVE products only (today's status), WAPE %: " + ", ".join(f"{k}={v}" for k, v in _ac.items()))
    rel = fc[fc.Used_Model != "COLD_START"].merge(act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"]) \
        .groupby(["Horizon", "Reliability"]).apply(lambda g: round(wape(g.actual, g.Forecast_Qty), 2), include_groups=False) \
        .unstack().reindex(columns=["High", "Medium", "Low"])
    rel.to_csv(run_dir / "final_scores_by_reliability.csv")
    print("\n[final] WAPE % by reliability flag:\n" + rel.to_string())
    if dem is not None:
        print("\n[final] demand model (stock-outs cleaned) vs sales model, WAPE %:\n" + dem.to_string(index=False))
    if cov is not None:
        print("\n[final] 80% interval coverage (target ~80%): " + ", ".join(f"{k}={v:.1%}" for k, v in cov.items()))
    if n_prev:
        print(f"\n[final] WARNING: final check already run {n_prev}x with this config. "
              "If you changed the model after seeing these numbers, they are no longer an honest holdout.")
    print(f"\n[final] saved -> {run_dir}")
    from . import tracking
    mt = tracking.scores_to_metrics(sc[sc.Method.isin(["Forecast", "MA3"])])
    if cov is not None:
        mt.update({f"coverage80_{h.replace('+', '')}": float(v) for h, v in cov.items()})
    mt.update({f"wape_{h.replace('+', '')}_active": float(v) for h, v in _ac.items()})
    tracking.log_run("final", run_dir, man, mt, tags={"previous_final_runs_with_this_config": str(n_prev)})


# ------------------------------------------------------------ production ----
def run_production(args):
    sel = _load_selected()
    from .data_prep import detect_last_closed, load_focus, load_sales
    # origin = last closed month (strict: refuses a half-loaded month) unless --origin is given explicitly
    _sales = load_sales()
    last_closed, _ = detect_last_closed(_sales, load_focus(sales=_sales), args.today, strict=args.origin is None)
    origin = args.origin or last_closed
    active_scope = C.SCOPE == "active"
    if active_scope:
        from .scope import apply_age_rules, apply_young_intervals, forecast_universe
        codes, scope_info = forecast_universe(load_sales(), origin)
        h, focus, info = prepare_history(origin, today=args.today, codes=codes)
    else:
        h, focus, info = prepare_history(origin, today=args.today)
        scope_info = {"scope": "focus_list", "products": len(focus)}
    feat = build_features(h)
    models = {}
    fc = forecast_origin(feat, origin, sel["config"], C.HORIZONS, sel["blend"], models_out=models)
    fc = add_cold_start(fc, focus, origin)
    if active_scope:
        fc = apply_age_rules(fc, feat, origin)
    fc = add_classes_and_intervals(fc, h, origin, sel)
    if active_scope:
        fc = apply_young_intervals(fc)
    fc = _add_demand(fc, h, origin, sel, system_flags=True)
    if active_scope and "Demand_Qty" in fc:
        new = fc["Product_Segment"] == "New"          # demand model not validated for new products
        fc.loc[new, "Demand_Qty"] = fc.loc[new, "Forecast_Qty"]
        fc.loc[new, "Demand_minus_Sales_Qty"] = 0.0
    from .reliability import add_reliability
    _raw = load_sales()
    _status = _raw.sort_values("YM").groupby("ItemCode")["Statusnumber"].last() if "Statusnumber" in _raw else None
    fc = add_reliability(fc, h, origin, _supply(True), _status)
    if args.status_rule:
        raw = load_sales()
        status = raw.sort_values("YM").groupby("ItemCode")["Statusnumber"].last()
        fc = apply_status_rule(fc, status)
        print(f"[production] status rule applied to {fc[fc.h == 1].Status_Rule_Applied.sum()} SKUs "
              f"(business rule, not backtested)")
    expected = focus
    if active_scope:
        from .scope import add_dormant_rows
        fc = add_dormant_rows(fc, scope_info.get("dormant", []), origin, C.HORIZONS)
        expected = sorted(set(focus) | set(scope_info.get("dormant", [])))
    _check_output(fc, expected, C.HORIZONS)
    run_dir = _new_run_dir("production", origin)
    man = {"mode": "production", "origin": origin, "target_col": C.TARGET_COL,
           "status_rule": bool(args.status_rule), "intervals": "Lower_80/Upper_80" if "Lower_80" in fc else None,
           "scope": scope_info,
           "forecast_months": [ym_label(_add(origin, k)) for k in C.HORIZONS],
           "selected_config": sel, "data": info, "env": _env(), "status": "COMMITTED"}
    if _supply(True) is not None:
        from .stockout_link import flags_summary
        man["stockout_flags"] = flags_summary(_supply(True))
    _finalize(run_dir, fc, man, f"forecast_horizon_{origin}.csv")
    _atomic_json(C.OUTPUT_ROOT / "production" / "latest.json",
                 {"origin": origin, "run_dir": run_dir.relative_to(C.OUTPUT_ROOT).as_posix(),
                  "forecast_file": man["forecast_file"], "forecast_sha256": man["forecast_sha256"]})
    tot = fc.groupby("Forecast_Month")[[c for c in ("Forecast_Qty", "Demand_Qty") if c in fc]].sum().round(0)
    m1 = fc[fc.h == 1]
    if "Product_Segment" in fc:
        print(f"[production] scope: {scope_info.get('products')} products "
              f"(dormant active, not forecast: {scope_info.get('dormant_active_not_forecast', 0)}) | "
              + ", ".join(f"{k} {int((m1.Product_Segment == k).sum())}" for k in ("Established", "New", "Dormant")))
    print("[production] reliability (M+1): " + ", ".join(
        f"{k} {int((m1.Reliability == k).sum())} SKUs / {m1.loc[m1.Reliability == k, 'Forecast_Qty'].sum() / m1.Forecast_Qty.sum():.0%} of volume"
        for k in ("High", "Medium", "Low")))
    print(f"[production] origin {ym_label(origin)} -> {len(fc)} rows, {fc.ItemCode.nunique()} SKUs")
    print(tot.to_string())
    print(f"[production] saved -> {run_dir}")
    from . import tracking
    mt = {f"forecast_total_M{k}": float(fc.loc[fc.h == k, "Forecast_Qty"].sum()) for k in C.HORIZONS}
    mt.update({f"products_{k.lower()}_M1": int((m1.Reliability == k).sum()) for k in ("High", "Medium", "Low")})
    mt["products"] = int(fc.ItemCode.nunique())
    tracking.log_run("production", run_dir, man, mt, models=models)


# ----------------------------------------------------------------- score ----
def run_score(args):
    base = C.OUTPUT_ROOT / "production"
    runs = sorted(base.glob(f"production_{args.origin}_*/manifest.json"))
    runs = [r for r in runs if json.loads(r.read_text()).get("status") == "COMMITTED"]
    if not runs:
        sys.exit(f"no committed production run for origin {args.origin}")
    man_path = runs[-1] if not args.run else Path(args.run) / "manifest.json"
    man = json.loads(man_path.read_text())
    fc = pd.read_csv(man_path.parent / man["forecast_file"])
    if sha256_file(man_path.parent / man["forecast_file"]) != man["forecast_sha256"]:
        sys.exit("forecast file hash mismatch - run was modified after commit")
    test = None
    if args.actuals:                      # early-delivered month: TEST actuals only, never training data
        from .data_prep import load_test_actuals
        test = load_test_actuals(args.actuals)
        months = sorted(set(fc.Target_YM) & set(test.YM))
        if not months:
            sys.exit(f"{args.actuals} has none of the forecast months {sorted(fc.Target_YM.unique())}")
        if min(months) <= man["origin"]:
            sys.exit("test actuals must be after the forecast origin")
        act = test[test.YM.isin(months)][["ItemCode", "YM", "actual"]]
        source = f"test file {Path(args.actuals).name}"
    else:
        act = actuals_for(sorted(fc.Target_YM.unique()), today=args.today)
        source = Path(C.SALES_PATH).name
    if act.empty:
        sys.exit("none of the forecast months are closed yet")
    print(f"[score] run {man_path.parent.name}, actuals from {source}: months {sorted(act.YM.unique())}")
    sc = score(fc, act)
    sup = _supply(True)
    if test is not None and sup is not None:
        sup = pd.concat([sup, _test_month_supply(test, sorted(act.YM.unique()))], ignore_index=True)
    m = fc[fc.Used_Model != "COLD_START"].merge(act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
    extra = []
    if sup is not None:
        m = m.merge(sup[["ItemCode", "Time_Index", "Hindsight_StockOut_Flag"]],
                    left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "Time_Index"], how="left")
        for (hz, mo), g in m.groupby(["Horizon", "Forecast_Month"]):
            n = g[g.Hindsight_StockOut_Flag != 1]
            extra.append(dict(Origin_YM=man["origin"], Horizon=hz, Forecast_Month=mo,
                              Method="Forecast (normal-stock months)", SKUs=len(n),
                              Actual=round(n.actual.sum(), 2), Forecast=round(n.Forecast_Qty.sum(), 2),
                              WAPE=round(wape(n.actual, n.Forecast_Qty), 3),
                              Bias=round(100 * (n.Forecast_Qty.sum() - n.actual.sum()) / max(n.actual.sum(), 1), 3)))
            if "Demand_Qty" in n:
                extra.append(dict(Origin_YM=man["origin"], Horizon=hz, Forecast_Month=mo,
                                  Method="Demand (normal-stock months)", SKUs=len(n), Actual=round(n.actual.sum(), 2),
                                  Forecast=round(n.Demand_Qty.sum(), 2), WAPE=round(wape(n.actual, n.Demand_Qty), 3),
                                  Bias=round(100 * (n.Demand_Qty.sum() - n.actual.sum()) / max(n.actual.sum(), 1), 3)))
    from .data_prep import active_skus
    ma = m[m.ItemCode.isin(active_skus())]
    for (hz, mo), g in ma.groupby(["Horizon", "Forecast_Month"]):
        extra.append(dict(Origin_YM=man["origin"], Horizon=hz, Forecast_Month=mo, Method="Forecast (active SKUs)",
                          SKUs=len(g), Actual=round(g.actual.sum(), 2), Forecast=round(g.Forecast_Qty.sum(), 2),
                          WAPE=round(wape(g.actual, g.Forecast_Qty), 3),
                          Bias=round(100 * (g.Forecast_Qty.sum() - g.actual.sum()) / max(g.actual.sum(), 1), 3)))
    if "Reliability" in m:
        for (hz, mo, lv), g in m.groupby(["Horizon", "Forecast_Month", "Reliability"]):
            extra.append(dict(Origin_YM=man["origin"], Horizon=hz, Forecast_Month=mo, Method=f"Forecast ({lv} reliability)",
                              SKUs=len(g), Actual=round(g.actual.sum(), 2), Forecast=round(g.Forecast_Qty.sum(), 2),
                              WAPE=round(wape(g.actual, g.Forecast_Qty), 3),
                              Bias=round(100 * (g.Forecast_Qty.sum() - g.actual.sum()) / max(g.actual.sum(), 1), 3)))
    if "Product_Segment" in m:
        for (hz, mo, seg), g in m.groupby(["Horizon", "Forecast_Month", "Product_Segment"]):
            extra.append(dict(Origin_YM=man["origin"], Horizon=hz, Forecast_Month=mo, Method=f"Forecast ({seg} products)",
                              SKUs=len(g), Actual=round(g.actual.sum(), 2), Forecast=round(g.Forecast_Qty.sum(), 2),
                              WAPE=round(wape(g.actual, g.Forecast_Qty), 3),
                              Bias=round(100 * (g.Forecast_Qty.sum() - g.actual.sum()) / max(g.actual.sum(), 1), 3)))
    if {"Lower_80", "Upper_80"} <= set(m.columns):
        for (hz, mo), g in m.groupby(["Horizon", "Forecast_Month"]):
            cov = ((g.actual >= g.Lower_80) & (g.actual <= g.Upper_80)).mean()
            print(f"[score] {hz} {mo}: 80% range covered {cov:.1%} of {len(g)} SKUs")
    if extra:
        sc = pd.concat([sc, pd.DataFrame(extra)], ignore_index=True)
    sc.insert(0, "run", man_path.parent.name)
    sc["Actuals_Source"] = source
    sc["scored_at_utc"] = _now().isoformat()
    log = C.OUTPUT_ROOT / "live_scores.csv"
    allv = pd.concat([pd.read_csv(log), sc]) if log.exists() else sc
    if "Actuals_Source" not in allv:
        allv["Actuals_Source"] = "sales.csv"
    allv["Actuals_Source"] = allv["Actuals_Source"].fillna("sales.csv")
    allv = allv.drop_duplicates(["run", "Horizon", "Method", "Actuals_Source"], keep="last")
    allv.to_csv(log, index=False)
    print(sc.pivot_table(index=["Horizon", "Forecast_Month"], columns="Method", values="WAPE").round(2).to_string())
    print(f"[score] appended to {log}")
    from . import tracking
    mt = tracking.scores_to_metrics(sc[sc.Method.isin(["Forecast", "MA3", "Forecast (normal-stock months)",
                                                       "Forecast (active SKUs)"])])
    if {"Lower_80", "Upper_80"} <= set(m.columns):
        for hz, g in m.groupby("Horizon"):
            mt[f"coverage80_{hz.replace('+', '')}"] = float(((g.actual >= g.Lower_80) & (g.actual <= g.Upper_80)).mean())
    tracking.log_run("score", man_path.parent, man, mt,
                     tags={"actuals_source": source, "scored_months": ",".join(map(str, sorted(act.YM.unique())))})


def _test_month_supply(test: pd.DataFrame, months: list[int]) -> pd.DataFrame:
    """Stock-out flags for test months, built the same way as supply_monthly (cover rule, stock-out
    system flags where present). Used ONLY to split the test score into normal-stock / stock-out months."""
    try:
        from .build_supply import build_supply_monthly, load_raw
        from .data_prep import load_sales
        from .stockout_link import apply_flags, load_flags
        raw = load_sales()
        base = raw[raw.YM < min(months)]
        rows = test[test.YM.isin(months)]
        s = pd.concat([base, rows[[c for c in base.columns if c in rows.columns]]], ignore_index=True)
        s["Time_Index"] = s["YM"]
        r = load_raw()
        sm = build_supply_monthly(s, r["gr"], r["cc"], max(months))
        return apply_flags(sm[sm.Time_Index.isin(months)], load_flags(quiet=True))
    except Exception as e:                                   # scoring still works without the split
        print(f"[score] WARNING: no stock-out split for test months ({e})")
        return pd.DataFrame(columns=["ItemCode", "Time_Index", "Hindsight_StockOut_Flag"])


# --------------------------------------------------------------- compare ----
def run_compare(args):
    runs = sorted((C.OUTPUT_ROOT / "final").glob("final_*/manifest.json"))
    if not runs:
        sys.exit("run `final` first")
    man = json.loads(runs[-1].read_text())
    ours = pd.read_csv(runs[-1].parent / man["forecast_file"])
    other = pd.read_csv(args.other)
    for c in ("ItemCode", "Forecast_Month", "Forecast_Qty"):
        if c not in other.columns:
            sys.exit(f"{args.other} has no {c} column")
    if "History_Base_Month" in other.columns:
        base = set(other["History_Base_Month"].astype(str).str[:7])
        if base != {ym_label(man["origin"])}:
            sys.exit(f"other file is based on {base}, expected {ym_label(man['origin'])} - not comparable")
    other = other.assign(ItemCode=pd.to_numeric(other["ItemCode"], errors="coerce").astype("Int64"),
                         Forecast_Month=other["Forecast_Month"].astype(str).str[:7])
    m = ours.merge(other[["ItemCode", "Forecast_Month", "Forecast_Qty"]].rename(columns={"Forecast_Qty": "Other_Qty"}),
                   on=["ItemCode", "Forecast_Month"], how="inner")
    act = actuals_for(sorted(m.Target_YM.unique()), today=args.today)
    m = m.merge(act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
    m = m[m.Used_Model != "COLD_START"]
    rows = []
    for (hz, mo), g in m.groupby(["Horizon", "Forecast_Month"]):
        r = {"Horizon": hz, "Forecast_Month": mo, "SKUs": len(g)}
        for name, col in [("Forecast_Net", "Forecast_Qty"), (args.label, "Other_Qty"),
                          ("MA3", "Origin_MA3_Qty"), ("MA6", "Origin_MA6_Qty")]:
            r[f"{name}_WAPE"] = round(wape(g.actual, g[col]), 2)
        rows.append(r)
    out = pd.DataFrame(rows)
    path = runs[-1].parent / f"compare_vs_{args.label}.csv"
    out.to_csv(path, index=False)
    print(out.to_string(index=False))
    print(f"[compare] saved -> {path}")


# ------------------------------------------------------------------ main ----
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["dev", "final", "production", "score", "compare"])
    ap.add_argument("--origin", type=int, default=None, help="production: override origin; score: origin to score")
    ap.add_argument("--run", default=None, help="score: specific run directory")
    ap.add_argument("--actuals", default=None,
                    help="score: file with an early-delivered month (xlsx/csv, sales.csv columns) used as TEST "
                         "actuals only; never merged into training data")
    ap.add_argument("--other", default=None, help="compare: forecast CSV from another model")
    ap.add_argument("--label", default="legacy", help="compare: name for the other model")
    ap.add_argument("--status-rule", action="store_true",
                    help="production: fade discontinued SKUs / cap to-be & temp. discontinued (business rule)")
    ap.add_argument("--today", type=lambda s: date.fromisoformat(s), default=None,
                    help="override today's date (testing only), e.g. 2026-11-26")
    a = ap.parse_args(argv)
    if a.mode == "score" and not a.origin:
        ap.error("score needs --origin")
    if a.mode == "compare" and not a.other:
        ap.error("compare needs --other")
    {"dev": run_dev, "final": run_final, "production": run_production, "score": run_score,
     "compare": run_compare}[a.mode](a)


if __name__ == "__main__":
    main()
