import os, sys
from pathlib import Path
import pandas as pd
import numpy as np
import joblib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

def main():
    run_dir = ROOT / "training_runs_local" / "july2026_20261116T044110_737457Z"
    cand_path = run_dir / "candidate_forecast_horizon.csv"
    hist_path = ROOT / "data" / "fact_monthly_closed.csv.gz"
    compare_path = ROOT / "Compare table.xlsx"

    print("Loading data...")
    cand_df = pd.read_csv(cand_path)
    cand_df["ItemCode"] = cand_df["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)

    hist_df = pd.read_csv(hist_path, compression="gzip")
    hist_df["ItemCode"] = hist_df["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    m_col = "MonthNo" if "MonthNo" in hist_df.columns else "Month_Number"
    hist_df["Period"] = hist_df["Year"].astype(int) * 100 + hist_df[m_col].astype(int)

    # Compute trailing moving averages at July 2026 origin
    july_hist = hist_df[hist_df["Period"] <= 202607]
    ma3_july = july_hist.groupby("ItemCode").tail(3).groupby("ItemCode")["Secondary_Sales_Qty"].mean().to_dict()
    ma6_july = july_hist.groupby("ItemCode").tail(6).groupby("ItemCode")["Secondary_Sales_Qty"].mean().to_dict()
    ema3_july = july_hist.groupby("ItemCode")["Secondary_Sales_Qty"].apply(
        lambda s: float(s.ewm(span=3, adjust=False).mean().iloc[-1]) if len(s) else 0.0
    ).to_dict()

    comp_df = pd.read_excel(compare_path)
    comp_df["ItemCode"] = comp_df["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)

    # Test M+1 options:
    # Option A: Pure AI Champion (as currently in candidate_forecast_horizon)
    # Option B: Blend AI Champion + MA6 (50/50) on STABLE SKUs only
    # Option C: Blend AI Champion + MA3 (50/50) on STABLE SKUs only
    # Option D: Pure MA6 for all SKUs
    # Option E: Pure MA3 for all SKUs

    aug_acts = comp_df[(comp_df["Year"] == 2026) & (comp_df["MonthNo"] == 8)].set_index("ItemCode")["Secondary_Sales_Qty"].to_dict()
    m1_curr = cand_df[cand_df["Horizon"] == "M+1"].set_index("ItemCode")
    
    skus = [s for s in m1_curr.index if s in aug_acts]
    tot_act = sum(aug_acts[s] for s in skus)

    err_opt_a = sum(abs(aug_acts[s] - m1_curr.loc[s, "Forecast_Qty"]) for s in skus)
    
    # Opt B: 50/50 blend with MA6 for STABLE only
    opt_b_preds = {}
    for s in skus:
        b_type = m1_curr.loc[s, "Behavior_Type"]
        fc = m1_curr.loc[s, "Forecast_Qty"]
        if b_type == "STABLE":
            opt_b_preds[s] = 0.50 * fc + 0.50 * ma6_july.get(s, fc)
        else:
            opt_b_preds[s] = fc
    err_opt_b = sum(abs(aug_acts[s] - opt_b_preds[s]) for s in skus)

    # Opt C: 50/50 blend with MA3 for STABLE only
    opt_c_preds = {}
    for s in skus:
        b_type = m1_curr.loc[s, "Behavior_Type"]
        fc = m1_curr.loc[s, "Forecast_Qty"]
        if b_type == "STABLE":
            opt_c_preds[s] = 0.50 * fc + 0.50 * ma3_july.get(s, fc)
        else:
            opt_c_preds[s] = fc
    err_opt_c = sum(abs(aug_acts[s] - opt_c_preds[s]) for s in skus)

    err_ma6 = sum(abs(aug_acts[s] - ma6_july.get(s, 0)) for s in skus)
    err_ma3 = sum(abs(aug_acts[s] - ma3_july.get(s, 0)) for s in skus)

    print("\n=== M+1 (AUGUST 2026) CANDIDATE COMPARISON ===")
    print(f"Total August Actual: {tot_act:,.0f} across {len(skus)} SKUs")
    print(f"Option A (Pure AI Champion):          WAPE = {err_opt_a / tot_act * 100:.2f}%, Bias = {(sum(m1_curr.loc[s, 'Forecast_Qty'] for s in skus)-tot_act)/tot_act*100:+.2f}%")
    print(f"Option B (AI + MA6 50/50 on STABLE):  WAPE = {err_opt_b / tot_act * 100:.2f}%, Bias = {(sum(opt_b_preds[s] for s in skus)-tot_act)/tot_act*100:+.2f}%")
    print(f"Option C (AI + MA3 50/50 on STABLE):  WAPE = {err_opt_c / tot_act * 100:.2f}%, Bias = {(sum(opt_c_preds[s] for s in skus)-tot_act)/tot_act*100:+.2f}%")
    print(f"Pure MA6 Baseline (All SKUs):         WAPE = {err_ma6 / tot_act * 100:.2f}%, Bias = {(sum(ma6_july.get(s, 0) for s in skus)-tot_act)/tot_act*100:+.2f}%")
    print(f"Pure MA3 Baseline (All SKUs):         WAPE = {err_ma3 / tot_act * 100:.2f}%, Bias = {(sum(ma3_july.get(s, 0) for s in skus)-tot_act)/tot_act*100:+.2f}%")

if __name__ == "__main__":
    main()

