"""Which products are forecast, and how new products are handled.

Scope (production): every product whose CURRENT status is Active (Statusnumber == 1 in sales.csv)
and that sold something in the last DORMANT_MONTHS closed months. No dependence on
FocusItemCodes.xlsx or Budget.xlsx. Active products with no sales in DORMANT_MONTHS months are
"dormant": not forecast, listed separately. Optional data/scope_overrides.csv
(ItemCode, Action = include | exclude) adds or removes individual products.

Method by product age (months since first sale, at the forecast date). Chosen on dev origins
2025-07..2026-06: a rule replaced "average of last 2 months" only if it was better in BOTH halves.
    age 1-2 : last month's sales                      (all horizons)
    age 3-5 : last month's sales for next month, average of last 2 months later
    age 6-8 : average of last 2 months
    age 9+  : main model
The main model trains on all in-scope products with >= 6 months of history (tested: adding the
extra products does not change accuracy for the others, 26.19 % vs 26.18 %).
80 % ranges for ages 1-8: Forecast_Net/outputs/young_intervals.json (quantiles 5 / 95 % of the
relative error, calibrated on dev; 86 % coverage on the later half). For ages 1-2 the range is
very wide and of little practical use.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C

DORMANT_MONTHS = 12
MODEL_MIN_AGE = 9
OVERRIDES = C.ROOT / "data" / "scope_overrides.csv"
YOUNG_INTERVALS = C.OUTPUT_ROOT / "young_intervals.json"


def forecast_universe(raw: pd.DataFrame, last_closed: int) -> tuple[list[int], dict]:
    r = raw[raw["YM"] <= last_closed]
    status = raw.sort_values("YM").groupby("ItemCode")["Statusnumber"].last() if "Statusnumber" in raw else None
    active = set(status[status == 1].index.astype(int)) if status is not None else set(r["ItemCode"].astype(int))
    t_last = (last_closed // 100) * 12 + last_closed % 100 - 1
    recent = r[r["t"] > t_last - DORMANT_MONTHS]
    sold = set(recent[recent[C.TARGET_COL].clip(lower=0) > 0]["ItemCode"].astype(int))
    codes = active & sold
    dormant = sorted(active - sold)
    added, removed = [], []
    if OVERRIDES.exists():
        o = pd.read_csv(OVERRIDES)
        o["ItemCode"] = pd.to_numeric(o["ItemCode"], errors="coerce")
        o = o.dropna(subset=["ItemCode"]).astype({"ItemCode": int})
        act = o["Action"].astype(str).str.strip().str.lower()
        have = set(r["ItemCode"].astype(int))
        added = sorted(set(o.loc[act == "include", "ItemCode"]) & have - codes)
        removed = sorted(set(o.loc[act == "exclude", "ItemCode"]) & codes)
        codes = (codes | set(added)) - set(removed)
        dormant = sorted(set(dormant) - set(added))
    info = {"scope": "active_and_selling", "products": len(codes), "active": len(active),
            "dormant_active_not_forecast": len(dormant), "dormant": dormant,
            "override_added": added, "override_removed": removed, "dormant_months": DORMANT_MONTHS}
    return sorted(codes), info


def apply_age_rules(fc: pd.DataFrame, feat: pd.DataFrame, origin_ym: int) -> pd.DataFrame:
    """Replace the model forecast for products younger than MODEL_MIN_AGE months."""
    ot = (origin_ym // 100) * 12 + origin_ym % 100 - 1
    a = feat[feat["t"] == ot].set_index("ItemCode")
    last = (a["lag0"] * a["scale"]).fillna(0)
    prev = (a["lag1"] * a["scale"])
    ma2 = pd.concat([last, prev], axis=1).mean(axis=1, skipna=True)
    age = a["hist_len"]
    out = fc.copy()
    out["Product_Age_Months"] = out["ItemCode"].map(age)
    ag = out["Product_Age_Months"]
    young = ag < MODEL_MIN_AGE
    use_last = young & ((ag <= 2) | ((ag <= 5) & (out["h"] == 1)))
    use_ma2 = young & ~use_last
    lv, mv = out["ItemCode"].map(last), out["ItemCode"].map(ma2)
    out.loc[use_last, "Forecast_Qty"] = lv[use_last].round(2)
    out.loc[use_ma2, "Forecast_Qty"] = mv[use_ma2].round(2)
    out.loc[young, "AI_Forecast_Qty"] = np.nan
    out.loc[use_last, "Used_Model"] = "NEW_LAST_MONTH"
    out.loc[use_ma2, "Used_Model"] = "NEW_AVG_2_MONTHS"
    out.loc[young, "Routing_Reason"] = "NEW_PRODUCT_AGE_" + ag[young].astype(int).astype(str) + "M"
    out.loc[young, "Blend_Weight_AI"] = 0.0
    out.loc[young, "Fallback_Used"] = 0
    out["Product_Segment"] = np.where(young, "New", "Established")
    return out


def apply_young_intervals(fc: pd.DataFrame) -> pd.DataFrame:
    if not YOUNG_INTERVALS.exists() or "Product_Age_Months" not in fc:
        return fc
    t = pd.DataFrame(json.loads(YOUNG_INTERVALS.read_text())["table"])
    t["band"] = t["band"].astype(str)
    out = fc.copy()
    ag = out["Product_Age_Months"]
    out["_band"] = np.where(ag <= 2, "1-2", np.where(ag <= 5, "3-5", np.where(ag <= 8, "6-8", "")))
    out = out.merge(t.rename(columns={"band": "_band"}), on=["_band", "h"], how="left")
    young = out["_band"] != ""
    sc = out["Forecast_Qty"].clip(lower=1)
    out.loc[young, "Lower_80"] = np.clip(out["Forecast_Qty"] + out["q_lo"] * sc, 0, None)[young].round(2)
    out.loc[young, "Upper_80"] = (out["Forecast_Qty"] + out["q_hi"] * sc)[young].round(2)
    return out.drop(columns=["_band", "q_lo", "q_hi"])


def add_dormant_rows(fc: pd.DataFrame, dormant: list[int], origin_ym: int, horizons) -> pd.DataFrame:
    """Active products with no sales in DORMANT_MONTHS months: shown everywhere, NOT forecast.
    Forecast, range and demand are 0 and the row is labelled DORMANT (nothing is invented)."""
    dormant = sorted(set(dormant) - set(fc["ItemCode"]))
    if not dormant:
        return fc
    from .data_prep import t_to_ym, ym_label, ym_to_t
    ot = ym_to_t(origin_ym)
    rows = []
    for k in dormant:
        for h in horizons:
            r = {c: np.nan for c in fc.columns}
            r.update(ItemCode=k, h=h, Horizon=f"M+{h}", Forecast_Month=ym_label(t_to_ym(ot + h)),
                     Target_YM=t_to_ym(ot + h), Forecast_Qty=0.0, Used_Model="DORMANT",
                     Routing_Reason=f"NO_SALES_{DORMANT_MONTHS}_MONTHS", Fallback_Used=0, Blend_Weight_AI=0.0,
                     Origin_YM=origin_ym, History_Base_Month=ym_label(origin_ym), Product_Segment="Dormant")
            for c in ("Lower_80", "Upper_80", "Demand_Qty", "Demand_minus_Sales_Qty"):
                if c in fc.columns:
                    r[c] = 0.0
            if "Reliability" in fc.columns:
                r["Reliability"] = "Low"
                r["Reliability_Reasons"] = f"dormant: no sales in the last {DORMANT_MONTHS} months (not forecast)"
            rows.append(r)
    return pd.concat([fc, pd.DataFrame(rows)[fc.columns]], ignore_index=True)
