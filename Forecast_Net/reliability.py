"""Forecast reliability flag: High / Medium / Low per SKU, with the reasons.

Everything is known at the forecast origin (month-end):
  * sales history (data/sales.csv, months <= origin)
  * supply status of the closed origin month (data/supply_monthly.csv)
  * product status is used ONLY in production (it is today's snapshot, not as-of)

Rules are fixed and simple (not tuned). They were checked on the 12 dev origins and on
Aug-Oct 2026 before adoption (see validate()).

  Stock is judged at the origin MONTH-END (warehouse + QC = next month's opening stock in
  sales.csv, known at the forecast date), so stock that arrived late in the month counts.

  Strong reasons  -> Low:   stock-out now (still short at month-end) | stock-out in last 3 months and
                            still short | sales collapsed | not active
  Medium reasons:           recovering after stock-out (stock back) | low stock cover | small SKU (C class) |
                            erratic/lumpy demand | volatile sales | short history
  Level:  Low  = any strong reason or >= 2 medium reasons
          Medium = exactly 1 medium reason
          High = none
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data_prep import ym_to_t

LOW_COVER = 0.5          # months of stock (incl. that month's receipts) below which supply is at risk
COLLAPSE = 0.2           # last-3-month avg below 20 % of the prior 12 months
VOLATILE_CV = 0.6        # coefficient of variation of the last 6 months
SHORT_HISTORY = 12       # months


def month_end_stock(origin_ym: int, sales: pd.DataFrame | None = None) -> pd.Series:
    """Warehouse available + QC stock at the end of the origin month = opening stock of the next
    month in sales.csv. Only stock columns are read (that month's sales are never used)."""
    from .data_prep import load_sales, t_to_ym
    sales = load_sales() if sales is None else sales
    nxt = t_to_ym(ym_to_t(origin_ym) + 1)
    r = sales[sales["Time_Index"] == nxt].set_index("ItemCode")
    if r.empty:
        return pd.Series(dtype=float)
    return r["Available_Primary_Inventory_Qty"].clip(lower=0) + r.get("Inspection_Stock_Qty", 0)


def sku_signals(h: pd.DataFrame, origin_ym: int, supply: pd.DataFrame | None,
                end_stock: pd.Series | None = None) -> pd.DataFrame:
    """One row per SKU with the signals at the origin (uses only months <= origin and the
    origin month-end stock position)."""
    from .benchmark import classify
    wide = h.pivot(index="ItemCode", columns="t", values="y")
    ot = ym_to_t(origin_ym)
    # products launched after the origin have no signals yet (matters when h runs past the origin)
    wide = wide[wide[[c for c in wide.columns if c <= ot]].notna().any(axis=1)]
    cls = classify(wide, ot).set_index("ItemCode")
    past = wide[[c for c in wide.columns if c <= ot]]
    last6 = past.iloc[:, -6:]
    cv6 = last6.std(axis=1) / last6.mean(axis=1).replace(0, np.nan)
    sig = pd.DataFrame(index=cls.index)
    sig["abc"] = cls["abc"]
    sig["pattern"] = cls["pattern"]
    sig["collapse_ratio"] = cls["collapse_ratio"]
    sig["history"] = cls["history_months"]
    sig["cv6"] = cv6.reindex(sig.index)
    sig["stockout_now"] = 0
    sig["stockout_last3"] = 0
    sig["cover"] = np.nan
    if supply is not None:
        s = supply[supply.Time_Index <= origin_ym]
        months = sorted(s.Time_Index.unique())[-3:]
        now = s[s.Time_Index == origin_ym].set_index("ItemCode")
        sig["stockout_now"] = now["Hindsight_StockOut_Flag"].reindex(sig.index).fillna(0).astype(int)
        sig["stockout_last3"] = s[s.Time_Index.isin(months)].groupby("ItemCode").Hindsight_StockOut_Flag.sum() \
            .reindex(sig.index).fillna(0).astype(int)
        sig["cover"] = now["Hindsight_Cover_Months_Incl_Receipts"].reindex(sig.index)
        if end_stock is not None and len(end_stock):
            avg12 = now["Avg_Sales_12m_Prior"].reindex(sig.index).clip(lower=1)
            sig["cover_end"] = (end_stock.reindex(sig.index) / avg12)
    if "cover_end" not in sig:
        sig["cover_end"] = sig["cover"]           # no month-end position available: fall back
    return sig


def grade(sig: pd.DataFrame, status: pd.Series | None = None) -> pd.DataFrame:
    strong, medium = [], []
    for sku, r in sig.iterrows():
        s, m = [], []
        short_end = pd.isna(r.cover_end) or r.cover_end < LOW_COVER
        if r.stockout_now and short_end:
            s.append("stock-out now")
        elif r.stockout_last3 and short_end:
            s.append("stock-out in last 3 months, still short")
        elif r.stockout_now or r.stockout_last3:
            m.append("recovering after stock-out (stock back)")
        if pd.notna(r.collapse_ratio) and r.collapse_ratio < COLLAPSE:
            s.append("sales collapsed")
        if status is not None and status.get(sku, 1) != 1:
            s.append("not active (status today)")
        if not (r.stockout_now or r.stockout_last3) and pd.notna(r.cover_end) and r.cover_end < LOW_COVER:
            m.append("low stock cover")
        if r.abc == "C":
            m.append("small SKU (C class)")
        if r.pattern in ("erratic", "lumpy", "intermittent"):
            m.append(f"{r.pattern} demand")
        if pd.notna(r.cv6) and r.cv6 > VOLATILE_CV and r.pattern not in ("erratic", "lumpy", "intermittent"):
            m.append("volatile sales")
        if r.history <= 2:
            s.append("new product (under 3 months)")
        elif r.history <= 8:
            m.append("new product (3-8 months, simple method)")
        elif r.history < SHORT_HISTORY:
            m.append("short history")
        strong.append(s)
        medium.append(m)
    out = pd.DataFrame(index=sig.index)
    out["Reliability"] = ["Low" if (s or len(m) >= 2) else "Medium" if m else "High"
                          for s, m in zip(strong, medium)]
    out["Reliability_Reasons"] = ["; ".join(s + m) for s, m in zip(strong, medium)]
    return out


def add_reliability(fc: pd.DataFrame, h: pd.DataFrame, origin_ym: int, supply: pd.DataFrame | None,
                    status: pd.Series | None = None) -> pd.DataFrame:
    rel = grade(sku_signals(h, origin_ym, supply, month_end_stock(origin_ym)), status)
    out = fc.merge(rel, left_on="ItemCode", right_index=True, how="left")
    cold = out.Used_Model == "COLD_START"
    out.loc[cold, "Reliability"] = "Low"
    out.loc[cold, "Reliability_Reasons"] = "no sales history"
    out["Reliability"] = out["Reliability"].fillna("Low")
    out["Reliability_Reasons"] = out["Reliability_Reasons"].fillna("no signals available")
    return out
