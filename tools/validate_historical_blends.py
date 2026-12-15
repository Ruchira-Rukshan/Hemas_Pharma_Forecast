import os, sys
from pathlib import Path
import pandas as pd
import numpy as np
import joblib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.engines.horizon_forecast_engine import (
    _get_sku_profile,
    _forecast_horizon_qty,
    _select_horizon_champion
)

def run_validation():
    data_path = ROOT / "data" / "fact_monthly_closed.csv.gz"
    print(f"Loading data from {data_path}...")
    df = pd.read_csv(data_path, compression="gzip")
    df["ItemCode"] = df["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    m_col = "MonthNo" if "MonthNo" in df.columns else "Month_Number"
    df["Period"] = df["Year"].astype(int) * 100 + df[m_col].astype(int)

    # Load validated profiles from champion maps
    run_dir = ROOT / "training_runs_local" / "july2026_20261116T044110_737457Z" / "backend" / "models"
    champ_long = joblib.load(run_dir / "champion_long_map_df.pkl")
    champ_med = joblib.load(run_dir / "champion_medium_map_df.pkl")
    
    profiles = {}
    for _, r in pd.concat([champ_long, champ_med], ignore_index=True).iterrows():
        sku = str(r["ItemCode"]).strip().replace(".0", "")
        profiles[sku] = {
            "Behavior_Type": str(r.get("Behavior_Type", "STABLE")),
            "Demand_State": str(r.get("Demand_State", "MATURE")),
            "Promo_Profile": str(r.get("Promo_Profile", "NORMAL")),
            "Recurring_Bonus_SKU": int(r.get("Recurring_Bonus_SKU", 0)),
            "Bonus_Cycle_Length": int(r.get("Bonus_Cycle_Length", 0)),
            "Months_Since_Last_Bonus": int(r.get("Months_Since_Last_Bonus", 999)),
            "Avg_Bonus_Uplift": float(r.get("Avg_Bonus_Uplift", 1.0)),
            "Last_Bonus_Demand": float(r.get("Last_Bonus_Demand", 0.0)),
        }

    focus_path = ROOT / "data" / "Master Data" / "FocusItemCodes.xlsx"
    focus = pd.read_excel(focus_path)
    focus_codes = set(focus["Code"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True))
    
    df_focus = df[df["ItemCode"].isin(focus_codes)].copy()
    df_focus = df_focus.sort_values(["ItemCode", "Period"]).reset_index(drop=True)

    origins = [202507, 202509, 202511, 202512, 202601]
    
    def get_target_period(orig, h):
        y = orig // 100
        m = orig % 100
        m_tgt = m + h
        y_tgt = y + (m_tgt - 1) // 12
        m_tgt = ((m_tgt - 1) % 12) + 1
        return y_tgt * 100 + m_tgt

    records = []
    behav_records = []

    for orig in origins:
        print(f"\n--- Processing Historical Origin: {orig} ---")
        hist = df_focus[df_focus["Period"] <= orig].copy()
        
        # Origin-valid statistical baselines
        grp = hist.groupby("ItemCode")["Secondary_Sales_Qty"]
        last = grp.last().rename("Last").reset_index()
        ma3 = hist.groupby("ItemCode").tail(3).groupby("ItemCode")["Secondary_Sales_Qty"].mean().rename("MA3").reset_index()
        ma6 = hist.groupby("ItemCode").tail(6).groupby("ItemCode")["Secondary_Sales_Qty"].mean().rename("MA6").reset_index()
        ema3 = grp.apply(lambda s: float(s.ewm(span=3, adjust=False).mean().iloc[-1]) if len(s) else 0.0).rename("EMA3").reset_index()
        
        # Origin-valid SKU profiles
        sku_profiles = {}
        for item in hist["ItemCode"].unique():
            p_meta = profiles.get(item, {})
            prof = _get_sku_profile(hist, item, profile_meta=p_meta)
            sku_profiles[item] = prof
            
        for h in range(1, 7):
            tgt_period = get_target_period(orig, h)
            if tgt_period > 202607:
                continue
                
            actuals = df_focus[df_focus["Period"] == tgt_period][["ItemCode", "Secondary_Sales_Qty"]].copy()
            actuals.rename(columns={"Secondary_Sales_Qty": "Actual"}, inplace=True)
            
            merged = actuals.merge(last, on="ItemCode", how="inner")
            merged = merged.merge(ma3, on="ItemCode", how="inner")
            merged = merged.merge(ma6, on="ItemCode", how="inner")
            merged = merged.merge(ema3, on="ItemCode", how="inner")
            merged["Behavior_Type"] = merged["ItemCode"].apply(lambda s: profiles.get(s, {}).get("Behavior_Type", "STABLE"))
            
            # Compute Damped Horizon predictions from origin
            damped_preds = []
            for _, row in merged.iterrows():
                item = row["ItemCode"]
                prof = sku_profiles.get(item, _get_sku_profile(pd.DataFrame(), item))
                m1_est = float(row["EMA3"])
                qty, src = _forecast_horizon_qty(m1_est, h, prof)
                damped_preds.append(qty)
            merged["Damped"] = damped_preds
            
            # Candidate blends
            merged["Blend_50_50_EMA3"] = 0.50 * merged["Damped"] + 0.50 * merged["EMA3"]
            merged["Blend_70_30_EMA3"] = 0.70 * merged["Damped"] + 0.30 * merged["EMA3"]
            merged["Blend_30_70_EMA3"] = 0.30 * merged["Damped"] + 0.70 * merged["EMA3"]
            merged["Blend_50_50_MA6"]  = 0.50 * merged["Damped"] + 0.50 * merged["MA6"]
            merged["Blend_50_50_MA3"]  = 0.50 * merged["Damped"] + 0.50 * merged["MA3"]
            merged["Blend_40_40_20"]   = 0.40 * merged["Damped"] + 0.40 * merged["EMA3"] + 0.20 * merged["MA6"]

            candidate_models = [
                "Last", "MA3", "MA6", "EMA3", "Damped",
                "Blend_50_50_EMA3", "Blend_70_30_EMA3", "Blend_30_70_EMA3",
                "Blend_50_50_MA6", "Blend_50_50_MA3", "Blend_40_40_20"
            ]
            
            tot_act = merged["Actual"].sum()
            sku_count = len(merged)
            
            for model in candidate_models:
                abs_err = (merged[model] - merged["Actual"]).abs().sum()
                err = (merged[model] - merged["Actual"]).sum()
                wape = abs_err / tot_act * 100 if tot_act > 0 else 0
                bias = err / tot_act * 100 if tot_act > 0 else 0
                mae = abs_err / sku_count if sku_count > 0 else 0
                
                records.append({
                    "Origin": orig,
                    "Target_Period": tgt_period,
                    "Horizon": f"M+{h}",
                    "Horizon_Num": h,
                    "Model": model,
                    "WAPE": wape,
                    "Bias": bias,
                    "MAE": mae,
                    "SKU_Count": sku_count,
                    "Total_Actual": tot_act
                })
                
                # Behavior-level metrics
                for b_type, b_grp in merged.groupby("Behavior_Type"):
                    b_act = b_grp["Actual"].sum()
                    b_abs = (b_grp[model] - b_grp["Actual"]).abs().sum()
                    b_err = (b_grp[model] - b_grp["Actual"]).sum()
                    behav_records.append({
                        "Origin": orig,
                        "Target_Period": tgt_period,
                        "Horizon": f"M+{h}",
                        "Horizon_Num": h,
                        "Behavior_Type": b_type,
                        "Model": model,
                        "WAPE": b_abs / b_act * 100 if b_act > 0 else 0,
                        "Bias": b_err / b_act * 100 if b_act > 0 else 0,
                        "MAE": b_abs / len(b_grp) if len(b_grp) > 0 else 0,
                        "SKU_Count": len(b_grp),
                        "Total_Actual": b_act
                    })

    res_df = pd.DataFrame(records)
    out_csv = ROOT / "evaluation_reports" / "historical_blend_validation.csv"
    res_df.to_csv(out_csv, index=False)
    
    behav_df = pd.DataFrame(behav_records)
    behav_csv = ROOT / "evaluation_reports" / "historical_blend_by_behavior.csv"
    behav_df.to_csv(behav_csv, index=False)
    print(f"Saved behavior breakdown to {behav_csv}")

    # Summary by Behavior and Horizon
    behav_summary = behav_df.groupby(["Behavior_Type", "Horizon", "Horizon_Num", "Model"]).agg(
        Mean_WAPE=("WAPE", "mean"),
        Mean_Bias=("Bias", "mean"),
        Mean_MAE=("MAE", "mean"),
        SKU_Count=("SKU_Count", "first"),
        Eval_Count=("Origin", "count")
    ).reset_index().sort_values(["Behavior_Type", "Horizon_Num", "Mean_WAPE"])
    
    behav_summary_csv = ROOT / "evaluation_reports" / "historical_blend_by_behavior_summary.csv"
    behav_summary.to_csv(behav_summary_csv, index=False)
    print(f"Saved behavior summary to {behav_summary_csv}")
    
    print("\n================== BEHAVIOR-SPECIFIC OPTIMAL BLENDS ==================")
    for b_type in ["PROMO_DRIVEN", "STABLE", "VOLATILE", "INTERMITTENT"]:
        print(f"\n***** Behavior Segment: {b_type} *****")
        for h in [f"M+{i}" for i in range(1, 7)]:
            sub = behav_summary[(behav_summary["Behavior_Type"] == b_type) & (behav_summary["Horizon"] == h)]
            if len(sub) == 0:
                continue
            best_model = sub.iloc[0]["Model"]
            best_wape = sub.iloc[0]["Mean_WAPE"]
            runner_up = sub.iloc[1]["Model"] if len(sub) > 1 else "N/A"
            runner_wape = sub.iloc[1]["Mean_WAPE"] if len(sub) > 1 else 0.0
            print(f"  {h}: Best = {best_model:<18s} ({best_wape:5.2f}% WAPE) | Runner-up = {runner_up:<18s} ({runner_wape:5.2f}%)")

if __name__ == "__main__":
    run_validation()
