"""Build a PREVIEW of the extended v2 feed from the current v2 export, until Databricks re-exports it.

Adds the new model columns with the same rules as sql/sales_forecast_input_v2.sql:
opening warehouse split (previous month's closing), Bonus_Flag, Supply_Constraint_Flag,
First_Sale_Month. Invoice_Qty / Return_Qty are NOT in the current export, so the preview borrows
them from the old sales.csv (0 where sales.csv has no row). Preview only, never for production.

    python -m experiments.build_v2_preview
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "dw_exports" / "sales_forecast_input_v2.csv"
OUT = ROOT / "data" / "dw_exports" / "sales_forecast_input_v2_preview.parquet"


def main():
    v = pd.read_csv(SRC, low_memory=False).sort_values(["itemcode", "Time_Index"]).reset_index(drop=True)
    g = v.groupby("itemcode")
    for c in ("WH_Unrestricted_Qty", "WH_QC_Qty", "WH_Blocked_Qty"):
        v["Opening_" + c] = g[c].shift(1).fillna(0)          # first month: no earlier snapshot in the export
    v["Bonus_Flag"] = (v.Free_Qty > 0).astype(int)
    v["Supply_Constraint_Flag"] = np.where(~v.Opening_WH_Snapshot_Loaded.astype(bool), np.nan,
                                           (v.Opening_WH_Unrestricted_Qty <= 0).astype(float))
    ts = pd.to_datetime(v.Time_Index.astype(str), format="%Y%m")
    v["First_Sale_Month"] = ts.where(v.Net_Sales_Qty != 0).groupby(v.itemcode).transform("min").dt.strftime("%Y-%m-%d")
    s = pd.read_csv(ROOT / "data" / "sales.csv", low_memory=False, usecols=["Year", "MonthNo", "ItemCode", "Invoice_Qty", "Return_Qty"])
    s["Time_Index"] = s.Year * 100 + s.MonthNo
    v = v.merge(s[["ItemCode", "Time_Index", "Invoice_Qty", "Return_Qty"]], left_on=["itemcode", "Time_Index"],
                right_on=["ItemCode", "Time_Index"], how="left").drop(columns="ItemCode")
    v[["Invoice_Qty", "Return_Qty"]] = v[["Invoice_Qty", "Return_Qty"]].fillna(0)
    v.to_parquet(OUT, index=False)
    print(f"preview -> {OUT}  rows {len(v)}")


if __name__ == "__main__":
    main()
