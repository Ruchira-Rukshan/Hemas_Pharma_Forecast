"""Dev A/B: frozen config with vs without Distributor_Buffer_Flag (same rules as run_forecast dev).

    python -m experiments.dev_ab_drop_buffer
"""
from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd

from Forecast_Net import config as C
from Forecast_Net.data_prep import prepare_history
from Forecast_Net.model import build_features, forecast_origin, wape
from Forecast_Net.run_forecast import _add


def main():
    sel = json.loads(C.SELECTED_CONFIG.read_text())
    blend = {int(k): v for k, v in sel["blend"].items()}
    a_cfg = dict(sel["config"])
    b_cfg = dict(a_cfg, drop_features=list(a_cfg.get("drop_features", [])) + ["Distributor_Buffer_Flag"])
    cutoff = C.FINAL_CHECK_CUTOFF
    h, _, _ = prepare_history(cutoff, today=date(2026, 12, 15))
    feat = build_features(h)
    actual = h[["ItemCode", "YM", "y"]].rename(columns={"y": "actual"})
    origins = [o for o in C.DEV_ORIGINS if o < cutoff]
    res = {}
    for name, cfg in (("A_with_flag", a_cfg), ("B_without_flag", b_cfg)):
        fcs = [forecast_origin(feat, o, cfg, [k for k in C.HORIZONS if _add(o, k) <= cutoff], blend) for o in origins]
        res[name] = pd.concat(fcs).merge(actual, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"])
    rows = []
    for k in C.HORIZONS:
        pa = res["A_with_flag"][res["A_with_flag"].h == k].groupby("Origin_YM").apply(lambda x: wape(x.actual, x.Forecast_Qty), include_groups=False)
        pb = res["B_without_flag"][res["B_without_flag"].h == k].groupby("Origin_YM").apply(lambda x: wape(x.actual, x.Forecast_Qty), include_groups=False)
        rows.append({"horizon": f"M+{k}", "with_flag": round(pa.mean(), 3), "without_flag": round(pb.mean(), 3),
                     "origins_without_better": f"{int((pb < pa).sum())}/{len(pa)}"})
    t = pd.DataFrame(rows)
    print(t.to_string(index=False))
    (C.OUTPUT_ROOT / "dev_ab_drop_buffer.json").write_text(json.dumps(
        {"run_at": pd.Timestamp.now("UTC").isoformat(), "cutoff": cutoff, "origins": origins, "table": rows}, indent=2))


if __name__ == "__main__":
    main()
