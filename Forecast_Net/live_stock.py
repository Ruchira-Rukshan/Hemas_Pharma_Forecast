"""Live stock and delivery inputs for stock projection: ONE source for the supply exception list
(Forecast_Net/exceptions.py) and the dashboard Horizon page (backend/services/horizon_service.py).

    start stock  = warehouse available + QC + distributor stock at the START of the first forecast
                   month (sales.csv opening-stock columns of that month = previous month-end)
    arrivals     = receipts already booked in the first forecast month (data/raw_supply/PrimaryGRN.csv)
                   + confirmed pending deliveries (data/raw_supply/ToBeGRNs.csv, EA lines) in their due month;
                   overdue / due-in-the-first-month lines are assumed to arrive in the second month
No sales of the first forecast month are read, only its opening stock.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from . import config as C

RAW_DIR = C.RAW_SUPPLY_DIR


def opening_stock(sales: pd.DataFrame, first_month: str, items) -> pd.DataFrame:
    """ItemCode-indexed Start_WH, Start_Distributor, Start_Stock for the first forecast month (YYYY-MM)."""
    first = int(first_month.replace("-", ""))
    open_row = sales[sales.Time_Index == first].set_index("ItemCode")
    idx = pd.Index(items, name="ItemCode")
    if open_row.empty:
        # The first forecast month has no sales rows yet (forecast made right after the month closed).
        # Its opening stock is the previous month's closing stock, which the v2 feed carries:
        # WH_Unrestricted_Qty + WH_QC_Qty and DB_End_Qty (checked: equal to next month's opening on every product).
        prev = first - 1 if first % 100 > 1 else (first // 100 - 1) * 100 + 12
        end_row = sales[sales.Time_Index == prev].set_index("ItemCode")
        need = {"WH_Unrestricted_Qty", "WH_QC_Qty", "DB_End_Qty"}
        if end_row.empty or not need <= set(end_row.columns):
            raise ValueError(f"sales.csv has no opening-stock rows for {first_month}")
        wh = (end_row["WH_Unrestricted_Qty"].clip(lower=0) + end_row["WH_QC_Qty"]).reindex(idx).fillna(0)
        dist = end_row["DB_End_Qty"].clip(lower=0).reindex(idx).fillna(0)
        print(f"[stock] opening stock for {first_month} taken from the {prev} month-end stock")
        return pd.DataFrame({"Start_WH": wh, "Start_Distributor": dist, "Start_Stock": wh + dist})
    wh = (open_row["Available_Primary_Inventory_Qty"].clip(lower=0)
          + open_row.get("Inspection_Stock_Qty", 0)).reindex(idx).fillna(0)
    dist = open_row["Distributor_Inventory_Qty"].clip(lower=0).reindex(idx).fillna(0)
    return pd.DataFrame({"Start_WH": wh, "Start_Distributor": dist, "Start_Stock": wh + dist})


def arrivals(months: list[str], items, raw_dir: Path = RAW_DIR):
    """(arr, next_delivery, snapshot): arr = ItemCode x slot (0..len(months)-1) incoming quantity."""
    raw_dir = Path(raw_dir)
    idx = pd.Index(items, name="ItemCode")
    gr = pd.read_csv(raw_dir / "PrimaryGRN.csv", low_memory=False)
    gr["ItemCode"] = pd.to_numeric(gr["ItemCode"], errors="coerce")
    gr["Qty"] = pd.to_numeric(gr["Qty"], errors="coerce")
    gr = gr.dropna(subset=["ItemCode", "Qty"])
    gr["ItemCode"] = gr.ItemCode.astype(int)
    gr["DocDate"] = pd.to_datetime(gr.DocDate)
    m0 = pd.Period(months[0], "M")
    booked = gr[gr.DocDate.dt.to_period("M") == m0].groupby("ItemCode").Qty.sum()

    tb = pd.read_csv(raw_dir / "ToBeGRNs.csv")
    # ItemCode / OpenQty can arrive as text depending on the export: force numbers, so lookups by
    # ItemCode are by label, never by row position
    tb["ItemCode"] = pd.to_numeric(tb["ItemCode"], errors="coerce")
    tb["OpenQty"] = pd.to_numeric(tb["OpenQty"], errors="coerce")
    tb = tb.dropna(subset=["ItemCode", "OpenQty"])
    tb["ItemCode"] = tb["ItemCode"].astype(int)
    tb = tb[tb.UnitOfMeasure.astype(str).str.strip().str.upper() == "EA"].copy()
    tb["DeliveryDate"] = pd.to_datetime(tb.DeliveryDate)
    snap = pd.to_datetime(tb["CreationDate"]).max()
    per = tb.DeliveryDate.dt.to_period("M")
    pos = {m: i for i, m in enumerate(months)}
    # overdue or due in the (already running) first month -> next month
    tb["slot"] = [max(1, pos.get(str(p), 1 if p <= m0 else 99)) for p in per]
    tb = tb[tb.slot < len(months)]
    arr = tb.pivot_table(index="ItemCode", columns="slot", values="OpenQty", aggfunc="sum") \
        .reindex(columns=range(len(months)), fill_value=0.0)
    arr = arr.reindex(idx).fillna(0.0).astype(float)
    arr[0] = arr[0] + booked.reindex(idx).fillna(0.0).astype(float)
    next_del = tb.groupby("ItemCode").DeliveryDate.min().reindex(idx)
    return arr, next_del, snap


def stock_status(sales: pd.DataFrame, first_month: str) -> dict:
    """Facts for the UI: which month the opening stock is from."""
    first = int(first_month.replace("-", ""))
    rows = sales[sales.Time_Index == first]
    return {"opening_stock_month": first_month, "opening_stock_rows": int(len(rows)),
            "opening_stock_source": str(C.SALES_PATH)}
