import os, sys, hashlib
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.evaluate_holdout import load_actuals, load_locked_forecasts, codes

def main():
    actual_path = ROOT / "Compare table.xlsx"
    actual_df = load_actuals(str(actual_path))
    actual_m2 = actual_df[actual_df["Period"] == "2026-09"].set_index("ItemCode")["Actual"].to_dict()
    
    proposed_csv = ROOT / "evaluation_reports" / "proposed_candidate_forecast_horizon.csv"
    cand_df = pd.read_csv(proposed_csv)
    cand_df["ItemCode"] = codes(cand_df["ItemCode"])
    
    # Historical closed
    hist_path = ROOT / "data" / "fact_monthly_closed.csv.gz"
    hist_df = pd.read_csv(hist_path, compression="gzip")
    hist_df["ItemCode"] = codes(hist_df["ItemCode"])
    m_col = "MonthNo" if "MonthNo" in hist_df.columns else "Month_Number"
    hist_df["yearmonth"] = hist_df["Year"].astype(int) * 100 + hist_df[m_col].astype(int)
    july_hist = hist_df[hist_df["yearmonth"] <= 202607]
    
    ma6_dict = july_hist.groupby("ItemCode").tail(6).groupby("ItemCode")["Secondary_Sales_Qty"].mean().to_dict()
    ema3_dict = july_hist.groupby("ItemCode")["Secondary_Sales_Qty"].apply(
        lambda s: float(s.ewm(span=3, adjust=False).mean().iloc[-1]) if len(s) else 0.0
    ).to_dict()

    m2_rows = cand_df[cand_df["Horizon"] == "M+2"].copy()
    m2_rows = m2_rows[m2_rows["ItemCode"].isin(actual_m2)].copy()
    m2_rows["Actual"] = m2_rows["ItemCode"].map(actual_m2)
    
    tot_act = m2_rows["Actual"].sum()
    n_skus = len(m2_rows)

    # Candidate 1: In proposed_candidate_forecast_horizon.csv (HYBRID_EMA3_DAMPED_M2)
    pred_ema3_damped = m2_rows["Forecast_Qty"].values
    err_ema3 = np.abs(m2_rows["Actual"].values - pred_ema3_damped)
    wape_ema3 = err_ema3.sum() / tot_act * 100
    bias_ema3 = (pred_ema3_damped.sum() - tot_act) / tot_act * 100
    mae_ema3 = err_ema3.mean()
    sha_ema3 = hashlib.sha256(pred_ema3_damped.tobytes()).hexdigest()

    # Candidate 2: HYBRID_MA6_DAMPED_M2
    # In proposed: Forecast_Qty = 0.5 * Damped + 0.5 * EMA3 -> Damped = 2 * Forecast_Qty - EMA3
    # Then MA6 hybrid = 0.5 * Damped + 0.5 * MA6
    pred_ma6_damped = []
    for idx, r in m2_rows.iterrows():
        sku = r["ItemCode"]
        fc_ema3 = r["Forecast_Qty"]
        em = ema3_dict.get(sku, 0.0)
        ma = ma6_dict.get(sku, 0.0)
        damped = max(0.0, 2.0 * fc_ema3 - em)
        fc_ma6 = 0.50 * damped + 0.50 * ma
        pred_ma6_damped.append(fc_ma6)
        
    pred_ma6_damped = np.array(pred_ma6_damped)
    err_ma6 = np.abs(m2_rows["Actual"].values - pred_ma6_damped)
    wape_ma6 = err_ma6.sum() / tot_act * 100
    bias_ma6 = (pred_ma6_damped.sum() - tot_act) / tot_act * 100
    mae_ma6 = err_ma6.mean()
    sha_ma6 = hashlib.sha256(pred_ma6_damped.tobytes()).hexdigest()

    diff_skus = np.sum(np.abs(pred_ema3_damped - pred_ma6_damped) > 1e-4)

    print("\n=======================================================")
    print("M+2 (SEPTEMBER 2026) FORECAST PROVENANCE VERIFICATION")
    print("=======================================================")
    print(f"Total Matched SKUs: {n_skus} (out of {len(cand_df[cand_df['Horizon'] == 'M+2'])})")
    print(f"Total Actual Units: {tot_act:,.0f}")
    print(f"\nCandidate 1: HYBRID_EMA3_DAMPED_M2 (50% Damped + 50% EMA3)")
    print(f"  Forecast Total: {pred_ema3_damped.sum():,.2f}")
    print(f"  WAPE:           {wape_ema3:.4f}%")
    print(f"  Bias:           {bias_ema3:+.4f}%")
    print(f"  MAE:            {mae_ema3:.2f}")
    print(f"  SHA-256:        {sha_ema3}")

    print(f"\nCandidate 2: HYBRID_MA6_DAMPED_M2 (50% Damped + 50% MA6)")
    print(f"  Forecast Total: {pred_ma6_damped.sum():,.2f}")
    print(f"  WAPE:           {wape_ma6:.4f}%")
    print(f"  Bias:           {bias_ma6:+.4f}%")
    print(f"  MAE:            {mae_ma6:.2f}")
    print(f"  SHA-256:        {sha_ma6}")

    print(f"\nSKUs with differing predictions: {diff_skus} / {n_skus} ({diff_skus/n_skus*100:.1f}%)")
    print("=======================================================\n")

if __name__ == "__main__":
    main()

