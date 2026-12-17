"""Read the Databricks feed (sales_forecast_input_v2 / _latest snapshot) in the old sales.csv shape.

`load_sales` calls `to_sales_contract` automatically when the file it reads is a v2 export, so
pointing FORECAST_SALES_PATH at a v2 export (csv / parquet / xlsx) is all that is needed.

Column mapping (stock in sales.csv is OPENING stock = previous month's closing):

    sales.csv                         v2
    Year, MonthNo, ItemCode           year, monthno, itemcode
    Statusnumber, Net_Sales_Qty, Free_Qty     same
    Value, Primary_Sales_Qty          value, primary_sales_qty
    Invoice_Qty, Return_Qty           Invoice_Qty, Return_Qty
    Secondary_Sales_Qty               Invoice_Qty (the old extract had them equal)
    Available_Primary_Inventory_Qty   Opening_WH_Unrestricted_Qty
    Inspection_Stock_Qty              Opening_WH_QC_Qty
    Blocked_Stock_Qty                 Opening_WH_Blocked_Qty
    Total_Primary_Inventory_Qty       Opening_WH_Available_Qty
    Distributor_Inventory_Qty         Opening_Distributor_Inventory_Qty
    Bonus_Flag, Supply_Constraint_Flag        same (computed in the view)
    Distributor_Buffer_Flag           not in v2 (old rule unknown); 0, and the model does not use it

Each product starts at its first month with a secondary sale, as in the old extract.
The month-END stock columns of v2 are kept as WH_End_Qty / DB_End_Qty, so the month-end stock
features can come from the same file.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

V2_MARKER = "Opening_WH_Available_Qty"

_RENAME = {
    "year": "Year", "monthno": "MonthNo", "itemcode": "ItemCode", "value": "Value",
    "primary_sales_qty": "Primary_Sales_Qty",
}
_OPENING = {
    "Opening_WH_Unrestricted_Qty": "Available_Primary_Inventory_Qty",
    "Opening_WH_QC_Qty": "Inspection_Stock_Qty",
    "Opening_WH_Blocked_Qty": "Blocked_Stock_Qty",
    "Opening_WH_Available_Qty": "Total_Primary_Inventory_Qty",
    "Opening_Distributor_Inventory_Qty": "Distributor_Inventory_Qty",
}
NEEDED = ["year", "monthno", "itemcode", "Statusnumber", "Net_Sales_Qty", "Free_Qty", "value",
          "primary_sales_qty", "Invoice_Qty", "Return_Qty", "Bonus_Flag", "Supply_Constraint_Flag",
          *_OPENING]


def is_v2(df: pd.DataFrame) -> bool:
    return V2_MARKER in df.columns


def read_table(path) -> pd.DataFrame:
    """csv / parquet / xlsx by file suffix."""
    path = str(path)
    if path.lower().endswith(".parquet"):
        return pd.read_parquet(path)
    if path.lower().endswith((".xlsx", ".xls")):
        return pd.read_excel(path)
    return pd.read_csv(path, low_memory=False)


def to_sales_contract(v2: pd.DataFrame) -> pd.DataFrame:
    """v2 feed -> DataFrame with the sales.csv columns the forecast and stock-out code read."""
    missing = [c for c in NEEDED if c not in v2.columns]
    if missing:
        raise ValueError(f"v2 feed is missing columns {missing}. Re-create the view from "
                         "sql/sales_forecast_input_v2.sql (model columns were added 2026-12-15) and re-export.")
    d = v2.copy()
    end = d[["Available_Primary_Inventory_Qty", "Distributor_Inventory_Qty"]].rename(
        columns={"Available_Primary_Inventory_Qty": "WH_End_Qty", "Distributor_Inventory_Qty": "DB_End_Qty"})
    d = d.drop(columns=["Available_Primary_Inventory_Qty", "Distributor_Inventory_Qty", "totalstock"], errors="ignore")
    d = d.rename(columns={**_RENAME, **_OPENING})
    d[["WH_End_Qty", "DB_End_Qty"]] = end.to_numpy()
    d["Secondary_Sales_Qty"] = d["Invoice_Qty"]
    d["Return_Rate"] = np.where(d["Invoice_Qty"] > 0, d["Return_Qty"] / d["Invoice_Qty"].where(d["Invoice_Qty"] > 0), 0.0)
    d["Distributor_Buffer_Flag"] = 0
    d["Time_Index"] = d["Year"] * 100 + d["MonthNo"]
    d["Month"] = d["Year"].astype(int).astype(str) + "-" + d["MonthNo"].astype(int).astype(str).str.zfill(2) + "-01"
    for c in ("Bonus_Flag", "Supply_Constraint_Flag"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return trim_to_first_sale(d)


def trim_to_first_sale(d: pd.DataFrame) -> pd.DataFrame:
    """Each product starts at its first month with a secondary sale (the old extract's rule);
    products that never had one are left out. Uses First_Sale_Month when the view provides it."""
    ym = d["Year"] * 100 + d["MonthNo"]
    if "First_Sale_Month" in d.columns:
        fs = pd.to_datetime(d["First_Sale_Month"], errors="coerce")
        first = fs.dt.year * 100 + fs.dt.month
    else:
        first = ym.where(d["Net_Sales_Qty"] != 0).groupby(d["ItemCode"]).transform("min")
    keep = first.notna() & (ym >= first)
    return d[keep].reset_index(drop=True)
