"""Dev A/B through the PRODUCTION code path: frozen config with vs without month-end stock.

Same rules as `run_forecast dev`: cutoff 2026-07, origins 2025-07..2026-06, only actuals <= 2026-07.
Re-chooses blend weights for the new model the same way dev does. Writes the result to
Forecast_Net/outputs/dev_ab_month_end.json; selected_config.json is updated separately.

    python -m experiments.dev_ab_month_end
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import config as C  # noqa: E402
from Forecast_Net.data_prep import prepare_history  # noqa: E402
from Forecast_Net.model import build_features, forecast_origin, wape  # noqa: E402
from Forecast_Net.run_forecast import _add  # noqa: E402


def main():
    sel = json.loads(C.SELECTED_CONFIG.read_text())
    base_cfg = {k: v for k, v in sel["config"].items() if k != "extra_features"}
    new_cfg = dict(base_cfg, extra_features=C.MONTH_END_FEATURES)
    cutoff = C.FINAL_CHECK_CUTOFF
    h, focus, info = prepare_history(cutoff, today=date(2026, 12, 15))
    feat = build_features(h)
    actual = h[["ItemCode", "YM", "y"]].rename(columns={"y": "actual"})
    origins = [o for o in C.DEV_ORIGINS if o < cutoff]
    res = {}
    for name, cfg in (("A_current", base_cfg), ("B_month_end_stock", new_cfg)):
        fcs = []
        for o in origins:
            hz = [k for k in C.HORIZONS if _add(o, k) <= cutoff]
            fcs.append(forecast_origin(feat, o, cfg, hz))
            print(f"  {name} origin {o}", flush=True)
        res[name] = pd.concat(fcs).merge(actual, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])

    rows, blend_new = [], {}
    for k in C.HORIZONS:
        row = {"horizon": f"M+{k}"}
        for name, f in res.items():
            g = f[f.h == k]
            for w in C.BLEND_WEIGHTS:
                p = w * g.AI_Forecast_Qty + (1 - w) * g.Origin_MA3_Qty
                row[f"{name} w={w}"] = round(np.mean([wape(x.actual, p[x.index]) for _, x in g.groupby("Origin_YM")]), 3)
        # current model with its frozen weight vs new model with its best weight
        row["A_current (frozen w)"] = row[f"A_current w={sel['blend'][str(k)]}"]
        wbest = min(C.BLEND_WEIGHTS, key=lambda w: row[f"B_month_end_stock w={w}"])
        blend_new[k] = wbest
        row["B_new (best w)"] = row[f"B_month_end_stock w={wbest}"]
        row["B chosen w"] = wbest
        a = res["A_current"][res["A_current"].h == k]
        b = res["B_month_end_stock"][res["B_month_end_stock"].h == k]
        wa, wb = sel["blend"][str(k)], wbest
        pa = a.groupby("Origin_YM").apply(lambda x: wape(x.actual, wa * x.AI_Forecast_Qty + (1 - wa) * x.Origin_MA3_Qty), include_groups=False)
        pb = b.groupby("Origin_YM").apply(lambda x: wape(x.actual, wb * x.AI_Forecast_Qty + (1 - wb) * x.Origin_MA3_Qty), include_groups=False)
        row["origins B better"] = f"{int((pb < pa).sum())}/{len(pa)}"
        rows.append(row)
    t = pd.DataFrame(rows)
    show = ["horizon", "A_current (frozen w)", "B_new (best w)", "B chosen w", "origins B better"]
    print(t[show].to_string(index=False))
    out = {"run_at": pd.Timestamp.now("UTC").isoformat(), "cutoff": cutoff, "origins": origins,
           "table": t[show].to_dict(orient="records"),
           "mean_A": round(t["A_current (frozen w)"].mean(), 3), "mean_B": round(t["B_new (best w)"].mean(), 3),
           "blend_new": blend_new, "month_end_stock": info.get("month_end_stock")}
    (C.OUTPUT_ROOT / "dev_ab_month_end.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"mean WAPE: current {out['mean_A']}  ->  with month-end stock {out['mean_B']}; new blend {blend_new}")


if __name__ == "__main__":
    main()
