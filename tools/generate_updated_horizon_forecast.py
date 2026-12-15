import os, sys
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.engines.horizon_forecast_engine import build_horizon_forecast_table
from tools.evaluate_holdout import evaluate

def main():
    run_dir = ROOT / "training_runs_local" / "july2026_20261116T044110_737457Z"
    cand_path = run_dir / "candidate_forecast_horizon.csv"
    hist_path = ROOT / "data" / "fact_monthly_closed.csv.gz"
    actual_path = ROOT / "Compare table.xlsx"
    out_dir = ROOT / "evaluation_reports" / "proposed_optimized_eval"

    print(f"Loading candidate horizon from {cand_path}...")
    cand_df = pd.read_csv(cand_path)
    m1_df = cand_df[cand_df["Horizon"] == "M+1"].copy()
    print(f"Loaded M+1 rows: {len(m1_df)}")

    print(f"Loading historical closed data from {hist_path}...")
    hist_df = pd.read_csv(hist_path, compression="gzip")
    
    print("Building 6-month horizon forecast table with updated horizon selector...")
    horizon_df = build_horizon_forecast_table(
        forecast_df=m1_df,
        history_df=hist_df,
        horizon_months=6
    )
    print(f"Built horizon rows: {len(horizon_df)}")
    print("\nHorizon Champion Models distribution:")
    print(horizon_df.groupby(["Horizon", "Champion_Model"]).size())

    proposed_csv = ROOT / "evaluation_reports" / "proposed_candidate_forecast_horizon.csv"
    horizon_df.to_csv(proposed_csv, index=False)
    print(f"\nSaved proposed forecast table to {proposed_csv}")

    print("\nEvaluating against August-October holdout actuals (Compare table.xlsx)...")
    summary = evaluate(
        train_path=str(hist_path),
        compare_path=str(actual_path),
        prediction_path=str(proposed_csv),
        out_dir=str(out_dir)
    )

if __name__ == "__main__":
    main()
