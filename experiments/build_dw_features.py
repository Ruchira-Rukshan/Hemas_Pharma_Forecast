"""Build candidate features from the Databricks exports in data/dw_exports/.

Output (data/dw_exports/features/):
  monthly_features.parquet  ItemCode x YM, every value known at the END of month YM
  planner_forecast.parquet  ItemCode, Saved_YM, Target_YM, Planner_Qty
  product_static.parquet    ItemCode -> static master attributes

Hold-out rule: nothing after config.MAX_TRAIN_MONTH (202610) is written, so November 2026
can never reach training through these files.

    python -m experiments.build_dw_features
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import config as C  # noqa: E402

SRC = ROOT / "data" / "dw_exports"
OUT = SRC / "features"
CAP = C.MAX_TRAIN_MONTH


def ym_of(dates: pd.Series) -> pd.Series:
    d = pd.to_datetime(dates, errors="coerce")
    return d.dt.year * 100 + d.dt.month


def item_map() -> pd.Series:
    it = pd.read_excel(SRC / "dimitem.xlsx")
    return it.set_index("Id")["Code"].astype(int)


def month_end_stock() -> pd.DataFrame:
    """sales_forecast_input: warehouse and distributor stock at the END of month YM."""
    x = pd.read_excel(SRC / "sales_forecast_input.xlsx")
    x["YM"] = x["year"] * 100 + x["monthno"]
    return x.rename(columns={"itemcode": "ItemCode", "Available_Primary_Inventory_Qty": "WH_End_Qty",
                             "Distributor_Inventory_Qty": "DB_End_Qty"})[["ItemCode", "YM", "WH_End_Qty", "DB_End_Qty"]]


def distributor_breadth(idmap: pd.Series) -> pd.DataFrame:
    """secondarysalessummary: how many distributors sold the product, and concentration."""
    parts = [pd.read_csv(SRC / f, usecols=["Date", "DistributorId", "ItemId", "UnitQty"])
             for f in ("secondarysalessummary 2.csv", "secondarysalessummary 3.csv")]
    s = pd.concat(parts, ignore_index=True)
    s["YM"] = ym_of(s["Date"])
    s["ItemCode"] = s["ItemId"].map(idmap)
    s = s.dropna(subset=["ItemCode"])
    s["ItemCode"] = s["ItemCode"].astype(int)
    d = s.groupby(["ItemCode", "YM", "DistributorId"], as_index=False)["UnitQty"].sum()
    d = d[d["UnitQty"] > 0]
    g = d.groupby(["ItemCode", "YM"])
    out = g["DistributorId"].nunique().rename("Dist_Selling_N").to_frame()
    tot = g["UnitQty"].sum()
    out["Dist_Top1_Share"] = g["UnitQty"].max() / tot
    return out.reset_index()


def tender_sales(idmap: pd.Series) -> pd.DataFrame:
    """v_tender_factprimarysales (channel 33): tender / institutional units per month."""
    t = pd.read_excel(SRC / "v_tender_factprimarysales.xlsx", usecols=["Date", "ItemId", "UnitQty"])
    t["YM"] = ym_of(t["Date"])
    t["ItemCode"] = t["ItemId"].map(idmap)
    t = t.dropna(subset=["ItemCode"]).astype({"ItemCode": int})
    return t.groupby(["ItemCode", "YM"], as_index=False)["UnitQty"].sum().rename(columns={"UnitQty": "Tender_Qty"})


def planner_forecast(idmap: pd.Series) -> pd.DataFrame:
    """factuploadforecast: the demand planners' saved forecasts (saved month -> target month)."""
    u = pd.read_excel(SRC / "factuploadforecast.xlsx")
    u["ItemCode"] = u["ItemId"].map(idmap)
    u = u.dropna(subset=["ItemCode"]).astype({"ItemCode": int})
    u["Saved_YM"] = u["SavedMonthId"] // 100
    u["Target_YM"] = u["MonthId"] // 100
    u = u.sort_values("CreationDate").groupby(["ItemCode", "Saved_YM", "Target_YM"], as_index=False)["Qty"].last()
    return u.rename(columns={"Qty": "Planner_Qty"})


def product_static() -> pd.DataFrame:
    it = pd.read_excel(SRC / "dimitem.xlsx")
    keep = {"Code": "ItemCode", "Agency": "p_agency", "Category": "p_category", "Genaric": "p_generic",
            "Storage": "p_storage", "RegulatedStatus": "p_regulated", "ExpiryBearingParty": "p_expiry_party",
            "EphMRATC1": "p_atc1"}
    p = it[list(keep)].rename(columns=keep)
    p["ItemCode"] = p["ItemCode"].astype(int)
    for c in p.columns[1:]:
        p[c] = p[c].astype(str).str.strip().replace({"nan": "NA", "": "NA"})
    return p


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    idmap = item_map()
    stock = month_end_stock()
    breadth = distributor_breadth(idmap)
    tender = tender_sales(idmap)
    m = stock.merge(breadth, on=["ItemCode", "YM"], how="outer").merge(tender, on=["ItemCode", "YM"], how="outer")
    m = m[m["YM"] <= CAP]
    m.to_parquet(OUT / "monthly_features.parquet", index=False)
    pl = planner_forecast(idmap)
    pl = pl[pl["Saved_YM"] <= CAP]
    pl.to_parquet(OUT / "planner_forecast.parquet", index=False)
    product_static().to_parquet(OUT / "product_static.parquet", index=False)
    print(f"monthly_features: {len(m)} rows, months {m.YM.min()}..{m.YM.max()}")
    print(m.describe().T[["count", "mean", "max"]].round(2).to_string())
    print(f"planner_forecast: {len(pl)} rows, saved {pl.Saved_YM.min()}..{pl.Saved_YM.max()}")


if __name__ == "__main__":
    main()
