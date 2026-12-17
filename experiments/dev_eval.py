"""Dev score of the FROZEN config on whatever sales feed FORECAST_SALES_PATH points to.

Same rules as run_forecast dev: cutoff 2026-07, origins 2025-07..2026-06, frozen blend.
    FORECAST_SALES_PATH=<feed> python -m experiments.dev_eval <label>
"""
import json
import sys
from datetime import date

import numpy as np
import pandas as pd

from Forecast_Net import config as C
from Forecast_Net.data_prep import prepare_history
from Forecast_Net.model import build_features, forecast_origin, wape
from Forecast_Net.run_forecast import _add


def main(label):
    sel = json.loads(C.SELECTED_CONFIG.read_text())
    blend = {int(k): v for k, v in sel["blend"].items()}
    cutoff = C.FINAL_CHECK_CUTOFF
    h, focus, info = prepare_history(cutoff, today=date(2026, 12, 15))
    feat = build_features(h)
    actual = h[["ItemCode", "YM", "y"]].rename(columns={"y": "actual"})
    fcs = [forecast_origin(feat, o, sel["config"], [k for k in C.HORIZONS if _add(o, k) <= cutoff], blend)
           for o in C.DEV_ORIGINS if o < cutoff]
    f = pd.concat(fcs).merge(actual, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
    per = f.groupby(["h", "Origin_YM"]).apply(lambda x: wape(x.actual, x.Forecast_Qty), include_groups=False)
    out = {"label": label, "sales_file": str(C.SALES_PATH), "products": len(focus), "rows_scored": len(f),
           "by_origin": {f"{k}|{o}": round(v, 3) for (k, o), v in per.items()},
           "mean": {f"M+{k}": round(per.loc[k].mean(), 3) for k in C.HORIZONS}}
    (C.OUTPUT_ROOT / f"dev_eval_{label}.json").write_text(json.dumps(out, indent=2))
    print(label, out["mean"], "products", len(focus))


if __name__ == "__main__":
    main(sys.argv[1])
