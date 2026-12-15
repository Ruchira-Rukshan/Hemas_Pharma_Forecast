"""Does the new Databricks data make the forecast more accurate?

Each experiment = the frozen production model (same LightGBM settings, same blend weights)
plus ONE group of new features. Everything else is identical, so any change in error
comes from that data.

Back-test: origins 2025-07 .. 2026-09, horizons M+1..M+6, only target months <= 2026-10.
Final test: origin 2026-10 -> November 2026 (held-out file, never used for training or
choosing features).

    python -m experiments.build_dw_features            # once
    python -m experiments.run_feature_experiments E0 E1 E2     # back-test some experiments
    python -m experiments.run_feature_experiments --summary    # compare everything run so far
    python -m experiments.run_feature_experiments --november E0 E9   # final test
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import config as C  # noqa: E402
from Forecast_Net.data_prep import load_test_actuals, prepare_history, t_to_ym, ym_to_t  # noqa: E402
from Forecast_Net.model import FEATURES_BASE, _params, _with_target, build_features, wape  # noqa: E402

FEAT_DIR = ROOT / "data" / "dw_exports" / "features"
OUT = C.OUTPUT_ROOT / "experiments"
NOV_FILE = ROOT / "data" / "test_actuals" / "November_2026_Sales_All_Columns.xlsx"

ORIGINS = [202507, 202508, 202509, 202510, 202511, 202512, 202601, 202602, 202603,
           202604, 202605, 202606, 202607, 202608, 202609]
LAST_TARGET = 202610

CAT_FEATURES = ["p_agency", "p_category", "p_generic", "p_storage", "p_regulated", "p_expiry_party", "p_atc1"]

EXPERIMENTS = {
    "E0": ("Baseline: production model as it is", []),
    "E1": ("Month-end stock (warehouse + distributor)", ["wh_end_r", "db_end_r", "stock_end_cover"]),
    "E2": ("Distributor breadth (secondary by distributor)", ["dist_n", "dist_n_ratio6", "dist_top1"]),
    "E3": ("Tender / institutional sales", ["tender_r", "tender_r3"]),
    "E4": ("Primary vs secondary pipeline", ["prim_r3", "pipe_r3"]),
    "E5": ("Product master (agency, category, generic, ...)", CAT_FEATURES),
    "E6": ("Realised price change", ["price_chg6", "price_chg12"]),
    "E7": ("Planners' saved forecast", ["planner_r", "planner_vs_ma3"]),
}


# ---------------------------------------------------------------- features ---
def add_candidate_features(feat: pd.DataFrame) -> pd.DataFrame:
    d = feat.copy()
    m = pd.read_parquet(FEAT_DIR / "monthly_features.parquet")
    assert m["YM"].max() <= C.MAX_TRAIN_MONTH, "hold-out breach in monthly_features"
    m = m.drop(columns=[c for c in ("WH_End_Qty", "DB_End_Qty") if c in d.columns])   # now loaded by prepare_history
    d = d.merge(m, on=["ItemCode", "YM"], how="left").sort_values(["ItemCode", "t"]).reset_index(drop=True)
    g = d.groupby("ItemCode", sort=False)
    ma3 = d["ma3_raw"].clip(lower=1)

    d["wh_end_r"] = d["WH_End_Qty"] / d["scale"]
    d["db_end_r"] = d["DB_End_Qty"] / d["scale"]
    d["stock_end_cover"] = ((d["WH_End_Qty"] + d["DB_End_Qty"]) / ma3).clip(upper=24)

    d["dist_n"] = d["Dist_Selling_N"].fillna(0)
    d["dist_n_ratio6"] = d["dist_n"] / g["dist_n"].transform(lambda s: s.rolling(6, min_periods=1).mean()).clip(lower=1)
    d["dist_top1"] = d["Dist_Top1_Share"]

    d["Tender_Qty"] = d["Tender_Qty"].fillna(0)
    d["tender_r"] = d["Tender_Qty"] / d["scale"]
    d["tender_r3"] = g["Tender_Qty"].transform(lambda s: s.rolling(3, min_periods=1).sum()) / d["scale"]

    prim3 = g["Primary_Sales_Qty"].transform(lambda s: s.rolling(3, min_periods=1).sum())
    y3 = g["y"].transform(lambda s: s.rolling(3, min_periods=1).sum())
    d["prim_r3"] = prim3 / d["scale"]
    d["pipe_r3"] = (prim3 - y3) / d["scale"]

    price = (d["Value"] / d["y"].where(d["y"] > 0)).replace([np.inf, -np.inf], np.nan)
    d["_price"] = price.groupby(d["ItemCode"]).ffill()
    gp = d.groupby("ItemCode", sort=False)["_price"]
    d["price_chg6"] = (d["_price"] / gp.shift(6) - 1).clip(-1, 3)
    d["price_chg12"] = (d["_price"] / gp.shift(12) - 1).clip(-1, 3)

    p = pd.read_parquet(FEAT_DIR / "product_static.parquet")
    d = d.merge(p, on="ItemCode", how="left")
    for c in CAT_FEATURES:
        d[c] = d[c].fillna("NA").astype("category")
    return d


_PLANNER = None


def add_planner(d: pd.DataFrame, k: int) -> pd.DataFrame:
    """Planner forecast for month t+k, as saved in anchor month t (known by the end of t)."""
    global _PLANNER
    if _PLANNER is None:
        _PLANNER = pd.read_parquet(FEAT_DIR / "planner_forecast.parquet")
        assert _PLANNER["Saved_YM"].max() <= C.MAX_TRAIN_MONTH
    tgt = (d["t"] + k).map(t_to_ym)
    key = pd.DataFrame({"ItemCode": d["ItemCode"].to_numpy(), "Saved_YM": d["YM"].to_numpy(), "Target_YM": tgt.to_numpy()})
    q = key.merge(_PLANNER, on=["ItemCode", "Saved_YM", "Target_YM"], how="left")["Planner_Qty"].to_numpy()
    d = d.copy()
    d["planner_r"] = q / d["scale"].to_numpy()
    d["planner_vs_ma3"] = q / d["ma3_raw"].clip(lower=1).to_numpy()
    return d


# ---------------------------------------------------------------- model ------
def run_origin(feat, origin, cfg, feats, blend, horizons):
    ot = ym_to_t(origin)
    base = feat[feat["t"] <= ot]
    out = []
    for k in horizons:
        d = _with_target(base, k)
        if "planner_r" in feats:
            d = add_planner(d, k)
        tr = d[d["y_target"].notna() & (d["t_target"] <= ot) & (d["hist_len"] >= C.MIN_TRAIN_HISTORY)]
        model = lgb.train(_params(cfg), lgb.Dataset(tr[feats], tr["y_target"] / tr["scale"], weight=tr["scale"]),
                          num_boost_round=cfg["rounds"])
        a = d[d["t"] == ot]
        ai = np.clip(model.predict(a[feats]), 0, None) * a["scale"].to_numpy()
        w = blend.get(k, 1.0)
        short = a["hist_len"].to_numpy() < C.MIN_TRAIN_HISTORY
        ma3 = a["ma3_raw"].to_numpy()
        out.append(pd.DataFrame({"ItemCode": a["ItemCode"].to_numpy(), "Origin_YM": origin, "h": k,
                                 "Target_YM": t_to_ym(ot + k), "AI": ai, "MA3": ma3,
                                 "Forecast": np.where(short, ma3, w * ai + (1 - w) * ma3),
                                 "hist_len": a["hist_len"].to_numpy()}))
    return pd.concat(out, ignore_index=True)


def load_setup():
    sel = json.loads(C.SELECTED_CONFIG.read_text())
    blend = {int(k): v for k, v in sel["blend"].items()}
    h, focus, info = prepare_history(C.MAX_TRAIN_MONTH, today=date(2026, 12, 15))
    feat = add_candidate_features(build_features(h))
    return sel["config"], blend, h, focus, feat


def back_test(exp: str, cfg, blend, h, feat) -> pd.DataFrame:
    name, extra = EXPERIMENTS[exp]
    feats = FEATURES_BASE + extra
    actual = h[["ItemCode", "YM", "y"]].rename(columns={"YM": "Target_YM", "y": "actual"})
    rows, t0 = [], time.time()
    for o in ORIGINS:
        hz = [k for k in C.HORIZONS if t_to_ym(ym_to_t(o) + k) <= LAST_TARGET]
        fc = run_origin(feat, o, cfg, feats, blend, hz).merge(actual, on=["ItemCode", "Target_YM"])
        for k, g in fc.groupby("h"):
            rows.append(dict(Experiment=exp, Origin_YM=o, h=k, SKUs=len(g), Actual=g.actual.sum(),
                             WAPE_Forecast=wape(g.actual, g.Forecast), WAPE_AI=wape(g.actual, g.AI),
                             WAPE_MA3=wape(g.actual, g.MA3),
                             Bias_Forecast=100 * (g.Forecast.sum() - g.actual.sum()) / g.actual.sum()))
        print(f"  {exp} origin {o} done ({time.time() - t0:.0f}s)", flush=True)
    return pd.DataFrame(rows)


def november(exp: str, cfg, blend, h, focus, feat) -> dict:
    name, extra = EXPERIMENTS[exp]
    feats = FEATURES_BASE + extra
    fc = run_origin(feat, C.MAX_TRAIN_MONTH, cfg, feats, blend, [1])
    nv = load_test_actuals(NOV_FILE)[["ItemCode", "actual"]]
    m = fc.merge(nv, on="ItemCode")
    m.assign(Experiment=exp).to_csv(OUT / f"november_{exp}_forecasts.csv", index=False)
    return dict(Experiment=exp, Name=name, SKUs=len(m), Actual=round(m.actual.sum()),
                WAPE_Forecast=round(wape(m.actual, m.Forecast), 2), WAPE_AI=round(wape(m.actual, m.AI), 2),
                WAPE_MA3=round(wape(m.actual, m.MA3), 2),
                Bias_Forecast=round(100 * (m.Forecast.sum() - m.actual.sum()) / m.actual.sum(), 2))


def summary():
    files = sorted(OUT.glob("backtest_E*.csv"))
    s = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    base = s[s.Experiment == "E0"].set_index(["Origin_YM", "h"])
    rows = []
    for exp, g in s.groupby("Experiment"):
        g = g.set_index(["Origin_YM", "h"])
        common = g.index.intersection(base.index)
        diff = g.loc[common, "WAPE_Forecast"] - base.loc[common, "WAPE_Forecast"]
        rows.append({"Experiment": exp, "What was added": EXPERIMENTS.get(exp, ("?",))[0],
                     "Cells": len(g),
                     "WAPE all horizons": round(g.WAPE_Forecast.mean(), 2),
                     "WAPE M+1": round(g.xs(1, level="h").WAPE_Forecast.mean(), 2),
                     "WAPE M+3": round(g.xs(3, level="h").WAPE_Forecast.mean(), 2),
                     "WAPE M+6": round(g.xs(6, level="h").WAPE_Forecast.mean(), 2),
                     "vs baseline": round(diff.mean(), 2),
                     "cells better": f"{int((diff < -0.05).sum())}/{len(diff)}",
                     "Bias": round(g.Bias_Forecast.mean(), 2)})
    t = pd.DataFrame(rows).sort_values("WAPE all horizons")
    t.to_csv(OUT / "experiment_summary.csv", index=False)
    print(t.to_string(index=False))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("experiments", nargs="*")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--november", action="store_true")
    ap.add_argument("--combo", nargs="*", default=None, help="define E9 as these experiments combined, e.g. E1 E5")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    if a.combo:
        EXPERIMENTS["E9"] = ("Combined: " + " + ".join(a.combo),
                             [f for e in a.combo for f in EXPERIMENTS[e][1]])
    if a.summary:
        return summary()
    cfg, blend, h, focus, feat = load_setup()
    if a.november:
        res = [november(e, cfg, blend, h, focus, feat) for e in a.experiments]
        t = pd.DataFrame(res)
        t.to_csv(OUT / "november_test.csv", mode="a", header=not (OUT / "november_test.csv").exists(), index=False)
        print(t.to_string(index=False))
        return
    for e in a.experiments:
        r = back_test(e, cfg, blend, h, feat)
        r.to_csv(OUT / f"backtest_{e}.csv", index=False)
        print(f"{e}: mean WAPE {r.WAPE_Forecast.mean():.2f} (AI {r.WAPE_AI.mean():.2f}, MA3 {r.WAPE_MA3.mean():.2f})")


if __name__ == "__main__":
    main()
