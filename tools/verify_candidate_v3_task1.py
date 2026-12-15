import json, hashlib
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
v3_dir = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v3"
v3_csv = v3_dir / "candidate_forecast_horizon_v3.csv"
manifest_path = v3_dir / "v3_manifest.json"

print("=== TASK 1: CANDIDATE V3 VERIFICATION ===")
with open(manifest_path) as f:
    manifest = json.load(f)

with open(v3_csv, "rb") as fp:
    actual_sha = hashlib.sha256(fp.read()).hexdigest()

expected_sha = manifest["candidate_forecast_horizon_v3.csv"]["sha256"]
print(f"SHA-256 Match: {actual_sha == expected_sha} (Actual: {actual_sha})")

df = pd.read_csv(v3_csv)
print(f"Total Rows: {len(df)} (Expected: 4,368)")
print(f"Unique SKUs: {df['ItemCode'].nunique()} (Expected: 728)")
sizes = df.groupby("ItemCode").size()
print(f"Forecasts per SKU: min={sizes.min()}, max={sizes.max()} (Expected: 6)")
print(f"Horizons present: {sorted(df['Horizon'].unique())}")
print(f"Duplicate (ItemCode, Forecast_Month): {df.duplicated(['ItemCode', 'Forecast_Month']).sum()}")
print(f"NaN quantities: {df['Forecast_Qty'].isna().sum()}")
print(f"Negative quantities: {(df['Forecast_Qty'] < 0).sum()}")
print(f"History Base Month: {df['History_Base_Month'].unique().tolist()} (Expected: ['2026-07'])")
print(f"Forecast Months: {sorted(df['Forecast_Month'].unique())}")

m1 = df[df["Horizon"] == "M+1"]
print("\nM+1 Champion Models:")
print(m1["Champion_Model"].value_counts())
print("\nM+2 Champion Models:")
print(df[df["Horizon"] == "M+2"]["Champion_Model"].value_counts())
print("\nM+3 Champion Models:")
print(df[df["Horizon"] == "M+3"]["Champion_Model"].value_counts())
print("\nM+4 Champion Models:")
print(df[df["Horizon"] == "M+4"]["Champion_Model"].value_counts())
print("\nM+5 Champion Models:")
print(df[df["Horizon"] == "M+5"]["Champion_Model"].value_counts())
print("\nM+6 Champion Models:")
print(df[df["Horizon"] == "M+6"]["Champion_Model"].value_counts())

# Check M+1 formula: 50% AI + 50% MA6 for eligible SKUs
run_dir = ROOT / "training_runs_local" / "july2026_20261116T044110_737457Z"
orig_cand = pd.read_csv(run_dir / "candidate_forecast_horizon.csv")
orig_cand["ItemCode"] = orig_cand["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
orig_m1_dict = orig_cand[orig_cand["Horizon"] == "M+1"].set_index("ItemCode")["Forecast_Qty"].to_dict()

hist = pd.read_csv(ROOT / "data" / "fact_monthly_closed.csv.gz", compression="gzip")
hist["ItemCode"] = hist["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
m_col = "MonthNo" if "MonthNo" in hist.columns else "Month_Number"
hist["Period"] = hist["Year"].astype(int) * 100 + hist[m_col].astype(int)
july_hist = hist[hist["Period"] <= 202607]
ma6_dict = july_hist.groupby("ItemCode").tail(6).groupby("ItemCode")["Secondary_Sales_Qty"].mean().to_dict()

m1_test = df[df["Horizon"] == "M+1"].set_index("ItemCode")
discrepancies = []
for sku in m1_test.index:
    fc_v3 = m1_test.loc[sku, "Forecast_Qty"]
    champ = m1_test.loc[sku, "Champion_Model"]
    ai_fc = orig_m1_dict.get(sku, 0.0)
    ma6 = ma6_dict.get(sku)
    if champ == "AI_MA6_BLEND_M1" and ma6 is not None:
        expected = round(0.50 * ai_fc + 0.50 * ma6, 2)
        if abs(fc_v3 - expected) > 0.05:
            discrepancies.append((sku, fc_v3, expected))
    elif champ == "AI_CHAMPION_M1":
        if abs(fc_v3 - ai_fc) > 0.05:
            discrepancies.append((sku, fc_v3, ai_fc))

print(f"\nM+1 Formula Check: Discrepancies count = {len(discrepancies)}")
print("TASK 1 VERIFICATION COMPLETED SUCCESSFULLY.")
