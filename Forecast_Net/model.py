"""Global LightGBM, one direct model per horizon, trained on scale-normalised demand.

Leakage rules (enforced in code, tested in tests/test_forecast_net.py):
  * every feature at anchor month t uses only months <= t
  * a training row (anchor t, horizon k) is used only if t + k <= origin
  * forecasts for origin O are identical whether or not data after O exists
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import lightgbm as lgb

from . import config as C
from .data_prep import t_to_ym, ym_label, ym_to_t

FEATURES_BASE = (
    [f"lag{i}" for i in range(12)]
    + ["ma3", "ma6", "ma12", "std6", "zero6", "free_r", "free_r3", "ret_r", "dist_inv_r",
       "prim_r", "wh_r", "Bonus_Flag", "Supply_Constraint_Flag", "Distributor_Buffer_Flag",
       "hist_len", "log_scale", "target_month"]
)


SUPPLY_FEATURES = ["open_po_r", "cover_po", "receipt_r3", "so_now", "so_last3"]


def add_supply_features(feat: pd.DataFrame, supply: pd.DataFrame) -> pd.DataFrame:
    """Merge data/supply_monthly.csv. Every value at month t is known at the end of month t
    (open POs as of month-end, receipts booked in t, stock-out status of the closed month t).
    `so_flag` is also used to drop stock-out TARGET months when cleaning is switched on."""
    cols = ["ItemCode", "Time_Index", "Open_PO_Qty_EOM", "Cover_Months_Incl_OpenPO_EOM", "Receipt_Qty",
            "Hindsight_StockOut_Flag"]
    d = feat.merge(supply[cols], left_on=["ItemCode", "YM"], right_on=["ItemCode", "Time_Index"], how="left")
    d = d.drop(columns=["Time_Index_y"], errors="ignore").rename(columns={"Time_Index_x": "Time_Index"})
    g = d.groupby("ItemCode", sort=False)
    d["open_po_r"] = d["Open_PO_Qty_EOM"].fillna(0) / d["scale"]
    d["cover_po"] = d["Cover_Months_Incl_OpenPO_EOM"].clip(upper=24)
    d["receipt_r3"] = g["Receipt_Qty"].transform(lambda v: v.fillna(0).rolling(3, min_periods=1).sum()) / d["scale"]
    d["so_flag"] = d["Hindsight_StockOut_Flag"].fillna(0)
    d["so_now"] = d["so_flag"]
    d["so_last3"] = g["so_flag"].transform(lambda v: v.rolling(3, min_periods=1).sum())
    return d


def build_features(h: pd.DataFrame) -> pd.DataFrame:
    """Backward-looking features for every SKU-month row of the history."""
    d = h.sort_values(["ItemCode", "t"]).copy()
    g = d.groupby("ItemCode", sort=False)
    roll = lambda col, w, fn="mean", mp=1: g[col].transform(lambda s: getattr(s.rolling(w, min_periods=mp), fn)())
    d["scale"] = roll("y", 6).clip(lower=1.0)
    for i in range(12):
        d[f"lag{i}"] = g["y"].shift(i) / d["scale"]
    d["ma3_raw"] = roll("y", 3)
    d["ma6_raw"] = roll("y", 6)
    d["ma3"] = d["ma3_raw"] / d["scale"]
    d["ma6"] = d["ma6_raw"] / d["scale"]
    d["ma12"] = roll("y", 12) / d["scale"]
    d["std6"] = roll("y", 6, "std", 2) / d["scale"]
    d["zero6"] = g["y"].transform(lambda s: (s == 0).astype(float).rolling(6, min_periods=1).mean())
    d["free_r"] = d["Free_Qty"] / d["scale"]
    d["free_r3"] = roll("Free_Qty", 3) / d["scale"]
    d["ret_r"] = d["Return_Qty"] / d["scale"]
    d["dist_inv_r"] = d["Distributor_Inventory_Qty"] / d["scale"]
    d["prim_r"] = d["Primary_Sales_Qty"] / d["scale"]
    d["wh_r"] = d["Available_Primary_Inventory_Qty"] / d["scale"]
    d["hist_len"] = g.cumcount() + 1
    d["log_scale"] = np.log1p(d["scale"])
    if "WH_End_Qty" in d:          # month-end stock of month t: known at the end of t (anchor), no look-ahead
        d["wh_end_r"] = d["WH_End_Qty"] / d["scale"]
        d["db_end_r"] = d["DB_End_Qty"] / d["scale"]
        d["stock_end_cover"] = ((d["WH_End_Qty"] + d["DB_End_Qty"]) / d["ma3_raw"].clip(lower=1)).clip(upper=24)
    return d


def check_month_end_inputs(feat: pd.DataFrame, anchor: pd.DataFrame, feats: list[str], origin_ym: int) -> None:
    """Refuse to forecast with month-end stock features when that stock is missing for the origin month."""
    need = [f for f in feats if f in C.MONTH_END_FEATURES]
    if not need:
        return
    if not set(need) <= set(feat.columns):
        raise ValueError("the frozen model uses month-end stock features but no month-end stock was loaded - "
                         f"build {C.MONTH_END_STOCK_PATH.name}:  python -m Forecast_Net.month_end_stock --source <sales_forecast_input export>")
    cov = float(anchor["wh_end_r"].notna().mean()) if len(anchor) else 0.0
    if cov < C.MIN_MONTH_END_COVERAGE:
        raise ValueError(f"month-end stock covers only {cov:.0%} of products for origin {origin_ym} "
                         f"(need {C.MIN_MONTH_END_COVERAGE:.0%}) - refresh {C.MONTH_END_STOCK_PATH.name} from Databricks")


def _params(cfg: dict) -> dict:
    extra = {"tweedie_variance_power": cfg["tweedie_power"]} if "tweedie_power" in cfg else {}
    return dict(objective=cfg.get("objective", "l1"), learning_rate=cfg["learning_rate"], **extra, num_leaves=cfg["num_leaves"],
                min_data_in_leaf=cfg["min_data_in_leaf"], feature_fraction=0.8, bagging_fraction=0.8,
                bagging_freq=1, lambda_l2=1.0, verbose=-1, seed=C.SEED, deterministic=True,
                force_col_wise=True, num_threads=0)


def _with_target(feat: pd.DataFrame, k: int) -> pd.DataFrame:
    d = feat.copy()
    g = d.groupby("ItemCode", sort=False)
    d["y_target"] = g["y"].shift(-k)
    d["t_target"] = g["t"].shift(-k)
    d["target_month"] = (d["t"] + k) % 12 + 1
    if "so_flag" in d:
        d["so_target"] = g["so_flag"].shift(-k)
    return d


def forecast_origin(feat: pd.DataFrame, origin_ym: int, cfg: dict, horizons=C.HORIZONS,
                    blend: dict | None = None, models_out: dict | None = None) -> pd.DataFrame:
    """Forecast every SKU present at origin for the given horizons.

    `feat` may contain rows after the origin (dev mode); they are never used.
    `models_out`, if given, receives {horizon: (booster, feature_names)} for tracking.
    """
    ot = ym_to_t(origin_ym)
    feats = [x for x in FEATURES_BASE + list(cfg.get("extra_features", ())) if x not in cfg.get("drop_features", ())]
    base = feat[feat["t"] <= ot]
    anchor = base[base["t"] == ot].copy()
    max_h = cfg.get("extra_features_max_h")           # extra features only up to this horizon (None = all)
    if any(max_h is None or k <= max_h for k in horizons):
        check_month_end_inputs(feat, anchor, feats, origin_ym)
    base_feats = [x for x in feats if x not in cfg.get("extra_features", ())]
    out = []
    for k in horizons:
        feats_k = feats if (max_h is None or k <= max_h) else base_feats
        d = _with_target(base, k)
        tr = d[d["y_target"].notna() & (d["t_target"] <= ot) & (d["hist_len"] >= C.MIN_TRAIN_HISTORY)]
        if cfg.get("clean_stockout_targets"):
            tr = tr[tr["so_target"].fillna(0) != 1]            # learn demand, not "no stock"
        model = lgb.train(_params(cfg), lgb.Dataset(tr[feats_k], tr["y_target"] / tr["scale"],
                                                    weight=tr["scale"]), num_boost_round=cfg["rounds"])
        if models_out is not None:
            models_out[k] = (model, list(feats_k))
        a = anchor.copy()
        a["target_month"] = (ot + k) % 12 + 1
        ai = np.clip(model.predict(a[feats_k]), 0, None) * a["scale"].to_numpy()
        w = (blend or {}).get(k, 1.0)
        short = a["hist_len"].to_numpy() < C.MIN_TRAIN_HISTORY
        fc = np.where(short, a["ma3_raw"], w * ai + (1 - w) * a["ma3_raw"].to_numpy())
        out.append(pd.DataFrame({
            "ItemCode": a["ItemCode"].to_numpy(), "Horizon": f"M+{k}", "h": k,
            "Forecast_Month": ym_label(t_to_ym(ot + k)), "Target_YM": t_to_ym(ot + k),
            "Forecast_Qty": np.round(fc, 2), "AI_Forecast_Qty": np.round(ai, 2),
            "Origin_MA3_Qty": np.round(a["ma3_raw"].to_numpy(), 2),
            "Origin_MA6_Qty": np.round(a["ma6_raw"].to_numpy(), 2),
            "Blend_Weight_AI": np.where(short, 0.0, w),
            "Used_Model": np.where(short, "MA3_FALLBACK", "LGBM_DIRECT" if w == 1.0 else "LGBM_MA3_BLEND"),
            "Routing_Reason": np.where(short, "SHORT_HISTORY", "OK"),
            "Fallback_Used": short.astype(int),
            "History_Months": a["hist_len"].to_numpy(),
            "Origin_YM": origin_ym, "History_Base_Month": ym_label(origin_ym),
        }))
    return pd.concat(out, ignore_index=True)


def add_cold_start(fc: pd.DataFrame, focus: list[int], origin_ym: int, horizons=C.HORIZONS) -> pd.DataFrame:
    """Focus SKUs with no history get an explicit 0 forecast, clearly flagged (not invented)."""
    missing = sorted(set(focus) - set(fc["ItemCode"]))
    if not missing:
        return fc
    ot = ym_to_t(origin_ym)
    rows = [dict(ItemCode=s, Horizon=f"M+{k}", h=k, Forecast_Month=ym_label(t_to_ym(ot + k)),
                 Target_YM=t_to_ym(ot + k), Forecast_Qty=0.0, AI_Forecast_Qty=np.nan,
                 Origin_MA3_Qty=np.nan, Origin_MA6_Qty=np.nan, Blend_Weight_AI=0.0,
                 Used_Model="COLD_START", Routing_Reason="NO_HISTORY", Fallback_Used=1,
                 History_Months=0, Origin_YM=origin_ym, History_Base_Month=ym_label(origin_ym))
            for s in missing for k in horizons]
    return pd.concat([fc, pd.DataFrame(rows)], ignore_index=True)


def wape(actual, forecast) -> float:
    a, f = np.asarray(actual, float), np.asarray(forecast, float)
    return float(100 * np.abs(a - f).sum() / a.sum()) if a.sum() > 0 else float("nan")


def bias(actual, forecast) -> float:
    a, f = np.asarray(actual, float), np.asarray(forecast, float)
    return float(100 * (f.sum() - a.sum()) / a.sum()) if a.sum() > 0 else float("nan")


def score(fc: pd.DataFrame, actuals: pd.DataFrame) -> pd.DataFrame:
    """WAPE/bias per horizon for the blended forecast, raw AI, MA3 and MA6.

    Only SKU-months with a closed actual are scored; missing actual != zero.
    """
    m = fc.merge(actuals, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"], how="inner")
    m = m[m["Used_Model"] != "COLD_START"]
    rows = []
    for (o, hz, tm), g in m.groupby(["Origin_YM", "Horizon", "Forecast_Month"]):
        for name, col in [("Forecast", "Forecast_Qty"), ("AI_only", "AI_Forecast_Qty"),
                          ("MA3", "Origin_MA3_Qty"), ("MA6", "Origin_MA6_Qty")]:
            gc = g[g[col].notna()]           # new products have no AI / MA6 value: score where the method exists
            if gc.empty:
                continue
            rows.append(dict(Origin_YM=o, Horizon=hz, Forecast_Month=tm, Method=name, SKUs=len(gc),
                             Actual=round(gc["actual"].sum(), 2), Forecast=round(gc[col].sum(), 2),
                             WAPE=round(wape(gc["actual"], gc[col]), 3), Bias=round(bias(gc["actual"], gc[col]), 3)))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- v2 extras ----
STATUS_NAMES = {1: "Active", 2: "To be discontinued", 3: "Temp. discontinued", 4: "Discontinued/other"}


def add_classes_and_intervals(fc: pd.DataFrame, h: pd.DataFrame, origin_ym: int, sel: dict) -> pd.DataFrame:
    """Add ABC / demand-pattern class (data <= origin) and the 80% interval frozen in dev.

    Interval = Forecast + q * max(MA6, MA12, 1), q from selected_config["intervals"].
    """
    from .benchmark import classify
    wide = h.pivot(index="ItemCode", columns="t", values="y")
    ot = ym_to_t(origin_ym)
    cls = classify(wide, ot).set_index("ItemCode")
    past = wide[[c for c in wide.columns if c <= ot]]
    ma12 = past.iloc[:, -12:].mean(axis=1)
    ma6 = past.iloc[:, -6:].mean(axis=1)
    out = fc.copy()
    out["ABC_Class"] = out.ItemCode.map(cls["abc"]).fillna("C")
    out["Demand_Pattern"] = out.ItemCode.map(cls["pattern"]).fillna("no_history")
    out["Collapse_Ratio_L3_vs_Prior"] = out.ItemCode.map(cls["collapse_ratio"]).round(3)
    iv = sel.get("intervals")
    if iv:
        t = pd.DataFrame(iv["table"]).rename(columns={"group": "ABC_Class"})
        out = out.merge(t, on=["h", "ABC_Class"], how="left")
        s = np.maximum(out.ItemCode.map(ma6).fillna(0), out.ItemCode.map(ma12).fillna(0)).clip(lower=1)
        lo = np.clip(out.Forecast_Qty + out.q_lo * s, 0, None)
        hi = out.Forecast_Qty + out.q_hi * s
        cold = out.Used_Model == "COLD_START"
        out["Lower_80"] = np.where(cold, np.nan, np.round(lo, 2))
        out["Upper_80"] = np.where(cold, np.nan, np.round(hi, 2))
        out = out.drop(columns=["q_lo", "q_hi"])
    return out


def apply_status_rule(fc: pd.DataFrame, status: pd.Series) -> pd.DataFrame:
    """OPT-IN business rule (not backtestable: status is today's snapshot).

    Discontinued (4): fade from the last-3-month average to 0 by M+3.
    To be / temporarily discontinued (2, 3): cap at the last-3-month average.
    The model's own number is kept in Forecast_Qty_Model.
    """
    out = fc.copy()
    out["Status_Today"] = out.ItemCode.map(status).map(STATUS_NAMES).fillna("Unknown")
    out["Forecast_Qty_Model"] = out["Forecast_Qty"]
    st = out.ItemCode.map(status)
    l3 = out["Origin_MA3_Qty"].fillna(0)
    fade = np.clip(1 - (out["h"] - 1) / 2.0, 0, 1)            # M+1: 1, M+2: 0.5, M+3+: 0
    disc = st == 4
    out.loc[disc, "Forecast_Qty"] = np.minimum(out.loc[disc, "Forecast_Qty"], l3[disc] * fade[disc]).round(2)
    capm = st.isin([2, 3])
    out.loc[capm, "Forecast_Qty"] = np.minimum(out.loc[capm, "Forecast_Qty"], l3[capm]).round(2)
    out["Status_Rule_Applied"] = (disc | capm).astype(int)
    for c in ("Lower_80", "Upper_80"):
        if c in out:
            out.loc[disc | capm, c] = np.minimum(out.loc[disc | capm, c], out.loc[disc | capm, "Forecast_Qty"]
                                                 if c == "Lower_80" else out.loc[disc | capm, c])
    return out
