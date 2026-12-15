import os, sys, json, hashlib, shutil
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.engines.horizon_forecast_engine import (
    build_horizon_forecast_table,
    _get_sku_profile,
    _base_level,
    _apply_state_adjustment,
    _apply_promo_adjustment,
    _apply_horizon_uncertainty_cap,
    month_add,
    normalize_itemcode,
    safe_float
)
from tools.evaluate_holdout import evaluate

def build_candidate_v3():
    print("Building Candidate V3 Forecast...")
    # 1. Load July 2026 AI candidate forecast
    run_dir = ROOT / "training_runs_local" / "july2026_20261116T044110_737457Z"
    cand_path = run_dir / "candidate_forecast_horizon.csv"
    cand_df = pd.read_csv(cand_path)
    cand_df["ItemCode"] = normalize_itemcode(cand_df["ItemCode"])
    m1_df = cand_df[cand_df["Horizon"] == "M+1"].copy()
    print(f"Loaded July origin M+1 rows: {len(m1_df)}")

    # 2. Load historical facts up to July 2026
    hist_path = ROOT / "data" / "fact_monthly_closed.csv.gz"
    hist_df = pd.read_csv(hist_path, compression="gzip")
    hist_df["ItemCode"] = normalize_itemcode(hist_df["ItemCode"])
    m_col = "MonthNo" if "MonthNo" in hist_df.columns else "Month_Number"
    hist_df["yearmonth"] = hist_df["Year"].astype(int) * 100 + hist_df[m_col].astype(int)
    july_hist = hist_df[hist_df["yearmonth"] <= 202607].copy()

    # Compute origin-known MA6 and EMA3 at July 2026
    ma6_dict = july_hist.groupby("ItemCode").tail(6).groupby("ItemCode")["Secondary_Sales_Qty"].mean().to_dict()
    ema3_dict = july_hist.groupby("ItemCode")["Secondary_Sales_Qty"].apply(
        lambda s: float(s.ewm(span=3, adjust=False).mean().iloc[-1]) if len(s) else 0.0
    ).to_dict()
    hist_months_dict = july_hist.groupby("ItemCode")["yearmonth"].nunique().to_dict()

    # Load validated SKU profiles
    prof_path = ROOT / "evaluation_reports" / "sku_old_vs_new_comparison.csv"
    prof_df = pd.read_csv(prof_path)
    prof_df["ItemCode"] = normalize_itemcode(prof_df["ItemCode"])
    prof_dict = prof_df.set_index("ItemCode").to_dict(orient="index")

    # 3. Create M+1 V3: 50% AI + 50% MA6 for eligible SKUs (history >= 3 months)
    v3_m1_rows = []
    for idx, r in m1_df.iterrows():
        sku = r["ItemCode"]
        ai_fc = safe_float(r["Forecast_Qty"])
        h_len = hist_months_dict.get(sku, 0)
        ma6_val = ma6_dict.get(sku)

        if h_len >= 3 and ma6_val is not None and not np.isnan(ma6_val):
            # Eligible SKU
            blended_qty = 0.50 * ai_fc + 0.50 * float(ma6_val)
            source_detail = f"AI_MA6_50_50_BLEND::HIST_{h_len}M"
            champ_model = "AI_MA6_BLEND_M1"
        else:
            # Fallback for missing history
            blended_qty = ai_fc
            source_detail = f"AI_CHAMPION_FALLBACK::HIST_{h_len}M"
            champ_model = "AI_CHAMPION_M1"

        row_dict = r.to_dict()
        row_dict["Forecast_Qty"] = round(float(max(0.0, blended_qty)), 2)
        row_dict["Original_AI_Forecast_Qty"] = round(float(ai_fc), 2)
        row_dict["Origin_MA6_Qty"] = round(float(ma6_val), 2) if ma6_val is not None else 0.0
        row_dict["Forecast_Source"] = source_detail
        row_dict["Champion_Model"] = champ_model
        v3_m1_rows.append(row_dict)

    v3_m1_df = pd.DataFrame(v3_m1_rows)
    print(f"Created V3 M+1: {len(v3_m1_df)} SKUs, Total Forecast = {v3_m1_df['Forecast_Qty'].sum():,.2f}")

    # 4. Generate Horizons M+2 through M+6 from the new M+1 input
    # Horizon formulas:
    # M+2: HYBRID_MA6_DAMPED_M2 (50% Damped + 50% MA6)
    # M+3: HYBRID_EMA3_DAMPED_M3 (50% Damped + 50% EMA3)
    # M+4: HYBRID_MA6_DAMPED_M4 (50% Damped + 50% MA6)
    # M+5: HYBRID_MA6_DAMPED_M5 (50% Damped + 50% MA6)
    # M+6: HYBRID_EMA3_DAMPED_M6 (50% Damped + 50% EMA3)

    hist_by_sku = {str(k): g for k, g in july_hist.groupby("ItemCode")}
    all_horizon_rows = []

    for _, r in v3_m1_df.iterrows():
        item = str(r["ItemCode"])
        base_month = str(r["Forecast_Month"]) # '2026-08'
        m1_forecast = safe_float(r["Forecast_Qty"])

        sku_hist = hist_by_sku.get(item, pd.DataFrame())
        sku_meta = prof_dict.get(item)
        profile = _get_sku_profile(sku_hist, item, profile_meta=sku_meta)

        behavior = profile.get("behavior", "STABLE")
        demand_state = profile.get("demand_state", "MATURE")
        ema3 = float(profile.get("ema3", profile.get("roll3", 0.0)))
        roll3 = float(profile.get("roll3", 0.0))
        roll6 = float(profile.get("roll6", 0.0))
        base = _base_level(profile)

        ma3_qty = max(0.0, roll3)
        ma6_qty = max(0.0, roll6)
        ema3_qty = max(0.0, ema3)

        for h in range(1, 7):
            forecast_month = month_add(base_month, h - 1)

            if h == 1:
                qty = m1_forecast
                champ = r["Champion_Model"]
                source = r["Forecast_Source"]
            else:
                # Recalculate Damped Projection from the new M+1 forecast
                model_weight = max(0.30, 0.80 - (h - 2) * 0.10)
                base_weight = 1.0 - model_weight
                damped_qty = (m1_forecast * model_weight) + (base * base_weight)
                damped_qty = _apply_state_adjustment(damped_qty, profile, h)
                damped_qty, promo_rule = _apply_promo_adjustment(damped_qty, profile, h)
                damped_qty = _apply_horizon_uncertainty_cap(damped_qty, m1_forecast, profile, h)
                damped_qty = max(0.0, float(damped_qty))

                if promo_rule == "PROMO_CYCLE_UPLIFT":
                    qty = damped_qty
                    champ = f"PROMO_DIRECT_M{h}"
                    source = f"DAMPED_HORIZON_PROMO_CYCLE::{behavior}::{demand_state}"
                elif demand_state == "DYING_OR_INTERMITTENT":
                    qty = damped_qty
                    champ = f"DAMPED_DIRECT_M{h}"
                    source = f"DAMPED_HORIZON_DYING_DECAY::{behavior}::{demand_state}"
                elif behavior == "UNKNOWN" or profile.get("profile_status") == "MISSING_PROFILE":
                    if h in (2, 4, 5):
                        qty = 0.50 * damped_qty + 0.50 * ma6_qty
                        champ = f"HYBRID_MA6_DAMPED_M{h}"
                    elif h in (3, 6):
                        qty = 0.50 * damped_qty + 0.50 * ema3_qty
                        champ = f"HYBRID_EMA3_DAMPED_M{h}"
                    else:
                        qty = 0.50 * damped_qty + 0.50 * ma3_qty
                        champ = f"HYBRID_MA3_DAMPED_M{h}"
                    source = f"HORIZON_FALLBACK::MISSING_PROFILE_BLEND::M{h}"
                elif h in (2, 4, 5):
                    # HYBRID_MA6_DAMPED
                    qty = 0.50 * damped_qty + 0.50 * ma6_qty
                    champ = f"HYBRID_MA6_DAMPED_M{h}"
                    source = f"HORIZON_CHAMPION::MA6_DAMPED_BLEND::{behavior}"
                elif h in (3, 6):
                    # HYBRID_EMA3_DAMPED
                    qty = 0.50 * damped_qty + 0.50 * ema3_qty
                    champ = f"HYBRID_EMA3_DAMPED_M{h}"
                    source = f"HORIZON_CHAMPION::EMA3_DAMPED_BLEND::{behavior}"
                else:
                    qty = damped_qty
                    champ = f"DAMPED_DIRECT_M{h}"
                    source = f"DAMPED_HORIZON::{behavior}::{demand_state}"

            all_horizon_rows.append({
                "ItemCode": item,
                "Horizon": f"M+{h}",
                "Forecast_Month": forecast_month,
                "Forecast_Qty": round(float(qty), 2),
                "Forecast_Source": source,
                "Champion_Model": champ,
                "M1_Forecast_Qty": round(float(m1_forecast), 2),
                "Behavior_Type": behavior,
                "Demand_State": demand_state,
                "Promo_Profile": profile.get("promo_profile", "NORMAL"),
                "History_Base_Month": "2026-07",
                "Profile_Status": profile.get("profile_status", "VALIDATED")
            })

    v3_df = pd.DataFrame(all_horizon_rows)
    print(f"Total V3 Horizon rows: {len(v3_df)} (728 SKUs x 6 months)")
    print("\nV3 Horizon Champion Model distribution:")
    print(v3_df.groupby(["Horizon", "Champion_Model"]).size())

    # Create isolated directory: walk_forward_verified_candidate_v3
    out_dir = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v3"
    out_dir.mkdir(parents=True, exist_ok=True)
    v3_csv = out_dir / "candidate_forecast_horizon_v3.csv"
    v3_df.to_csv(v3_csv, index=False)
    print(f"\nSaved Candidate V3 forecast to {v3_csv}")

    # Retrospective evaluation on August-October holdout (without tuning)
    actual_path = ROOT / "Compare table.xlsx"
    out_eval_dir = out_dir / "retrospective_eval"
    out_eval_dir.mkdir(parents=True, exist_ok=True)
    
    print("\nRunning retrospective holdout evaluation for V3...")
    summary = evaluate(
        train_path=str(hist_path),
        compare_path=str(actual_path),
        prediction_path=str(v3_csv),
        out_dir=str(out_eval_dir)
    )

    # Build SHA-256 Manifest
    manifest = {}
    for p in sorted(out_dir.glob("*.csv")):
        with open(p, "rb") as fp:
            sha = hashlib.sha256(fp.read()).hexdigest()
        manifest[p.name] = {
            "bytes": p.stat().st_size,
            "sha256": sha
        }
    for p in sorted(out_eval_dir.glob("*.csv")):
        with open(p, "rb") as fp:
            sha = hashlib.sha256(fp.read()).hexdigest()
        manifest[f"retrospective_eval/{p.name}"] = {
            "bytes": p.stat().st_size,
            "sha256": sha
        }

    with open(out_dir / "v3_manifest.json", "w") as fp:
        json.dump(manifest, fp, indent=2)

    print("\nV3 Package Manifest:")
    print(json.dumps(manifest, indent=2))

if __name__ == "__main__":
    build_candidate_v3()

