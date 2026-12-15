"""Independent no-leakage check for Forecast_Net.   python tools/verify_no_leakage.py

Rebuilds the July-2026 forecast three ways and requires all three to be identical:

  A. FULL      the real sales.csv (has Aug, Sep, Oct, Nov rows)
  B. DELETED   a copy of sales.csv with every row after July 2026 physically removed
  C. CORRUPTED a copy where every sales/stock number after July 2026 is replaced by
               random garbage

If the model could see anything after its cutoff, B and C would differ from A.
It also compares A with the saved `final` run, and checks feature columns
for the known leakage risk (Statusnumber = today's status).
"""
import sys
import tempfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Forecast_Net import config as C                                  # noqa: E402
from Forecast_Net.data_prep import prepare_history                    # noqa: E402
from Forecast_Net.model import FEATURES_BASE, build_features, forecast_origin  # noqa: E402
from Forecast_Net.run_forecast import _load_selected                  # noqa: E402

CUTOFF = C.FINAL_CHECK_CUTOFF                 # 202607
JULY_TODAY = date(2026, 8, 15)                # pretend it is mid-August 2026


def run(sales_path: Path, today: date) -> pd.DataFrame:
    sel = _load_selected()
    h, _, _ = prepare_history(CUTOFF, today=today, sales_path=sales_path)
    fc = forecast_origin(build_features(h), CUTOFF, sel["config"], C.HORIZONS, sel["blend"])
    return fc.sort_values(["ItemCode", "h"]).reset_index(drop=True)


def main():
    ok = True
    raw = pd.read_csv(C.SALES_PATH, low_memory=False)
    after = (raw["Year"] * 100 + raw["MonthNo"]) > CUTOFF
    print(f"sales.csv: {len(raw):,} rows, {int(after.sum()):,} of them after {CUTOFF} (Aug-Nov)")

    with tempfile.TemporaryDirectory() as tmp:
        deleted = Path(tmp) / "sales_deleted.csv"
        raw[~after].to_csv(deleted, index=False)

        corrupted = Path(tmp) / "sales_corrupted.csv"
        bad = raw.copy()
        rng = np.random.default_rng(0)
        num_cols = [c for c in bad.columns if c not in ("Month", "Year", "MonthNo", "ItemCode", "Time_Index")
                    and pd.api.types.is_numeric_dtype(bad[c])]
        for c in num_cols:
            # big random values, so the closed-month volume check still passes
            bad.loc[after, c] = rng.integers(10_000, 1_000_000, int(after.sum()))
        bad.to_csv(corrupted, index=False)

        print("\nTraining the July model 3 times (about 1-2 minutes)...")
        a = run(C.SALES_PATH, date.today())
        b = run(deleted, JULY_TODAY)
        c = run(corrupted, date.today())

    for name, other in [("DELETED Aug-Nov ", b), ("CORRUPTED Aug-Nov", c)]:
        same_rows = len(a) == len(other) and (a.ItemCode.values == other.ItemCode.values).all()
        diff = float(np.abs(a.Forecast_Qty.values - other.Forecast_Qty.values).max()) if same_rows else float("inf")
        good = same_rows and diff == 0.0
        ok &= good
        print(f"  FULL vs {name}: max difference = {diff} units  -> {'PASS' if good else 'FAIL'}")

    finals = sorted((C.OUTPUT_ROOT / "final").glob("final_*/forecast_horizon_202607.csv"))
    if finals:
        saved = pd.read_csv(finals[-1])
        saved = saved[saved.Used_Model != "COLD_START"].copy()
        m = a.merge(saved[["ItemCode", "Horizon", "Forecast_Qty"]], on=["ItemCode", "Horizon"], suffixes=("", "_saved"))
        d = float(np.abs(m.Forecast_Qty - m.Forecast_Qty_saved).max())
        good = d <= 0.01                   # saved file is rounded to 2 decimals
        ok &= good
        print(f"  FULL vs saved final run ({finals[-1].parent.name}): max difference = {d} -> {'PASS' if good else 'FAIL'}")

    leaky = [f for f in FEATURES_BASE if "status" in f.lower()]
    print(f"  Statusnumber (today's status) used as feature: {'YES -> FAIL' if leaky else 'no -> PASS'}")
    ok &= not leaky

    print("\nRESULT:", "PASS - the July forecast cannot see any data after July 2026."
          if ok else "FAIL - investigate before trusting the Aug-Oct accuracy.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
