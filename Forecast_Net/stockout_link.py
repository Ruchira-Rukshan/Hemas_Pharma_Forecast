"""Contract between the forecast system and the stock-out system.

    Forecast system --forecast_horizon_latest.csv--> Stock-out system
          ^                                                |
          +---- stockout_flags_monthly.csv (closed months) +

1. Forecast -> stock-out  (backend/data/outputs/forecast_horizon_latest.csv, written by publish)
   The stock-out system projects stock with Demand_Qty (what customers would buy if stock were
   available), NOT Forecast_Qty (what will be sold). Lower_80 / Upper_80 are the sales range and
   Reliability tells planners how far to trust a row. check_forecast_for_stockout() refuses a file
   that is missing columns, mixes runs, or whose origin is too old.

2. Stock-out -> forecast  (data/stockout_flags_monthly.csv, written by the stock-out system)
   One row per SKU x CLOSED month: was the product out of stock that month? Used only to drop
   stock-out months from the demand model's training targets and to score on normal-stock months.
   Never a model input for a month that has not closed. Where the file has no row for a SKU-month,
   the forecast falls back to its own cover rule (Forecast_Net/build_supply.py, cover < 0.25 months).

   python -m Forecast_Net.stockout_link check     # validate both files + compare flags with the cover rule
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path

import pandas as pd

from . import config as C

FLAGS_PATH = Path(os.environ.get("STOCKOUT_FLAGS_PATH", C.ROOT / "data" / "stockout_flags_monthly.csv"))
FORECAST_PATH = C.ROOT / "backend" / "data" / "outputs" / "forecast_horizon_latest.csv"

# ---- stock-out -> forecast ---------------------------------------------------
FLAG_REQUIRED = ["ItemCode", "YM", "StockOut_Flag"]
FLAG_OPTIONAL = ["Days_Out_Of_Stock", "Cover_Months", "Source", "Flag_Version"]

# ---- forecast -> stock-out ---------------------------------------------------
FORECAST_REQUIRED = ["ItemCode", "Horizon", "Forecast_Month", "Demand_Qty", "Forecast_Qty",
                     "Lower_80", "Upper_80", "Reliability", "Run_ID", "History_Base_Month"]
# Origin may lag the last closed month by this many months (sales.csv is re-extracted a few days
# after month close). Older than that -> refused.
MAX_ORIGIN_LAG = int(os.environ.get("STOCKOUT_MAX_ORIGIN_LAG", "1"))


class ContractError(ValueError):
    pass


def _ym_add(ym: int, k: int) -> int:
    t = (ym // 100) * 12 + (ym % 100 - 1) + k
    return (t // 12) * 100 + t % 12 + 1


def last_closed_calendar_month(today: date | None = None) -> int:
    """The previous calendar month: the newest month that can be closed."""
    today = today or date.today()
    return _ym_add(today.year * 100 + today.month, -1)


# =============================================================================
# 2. stockout_flags_monthly  (stock-out system -> forecast)
# =============================================================================
def validate_flags(df: pd.DataFrame, today: date | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Return (clean flags, warnings). Raises ContractError on a broken file."""
    missing = [c for c in FLAG_REQUIRED if c not in df.columns]
    if missing:
        raise ContractError(f"stockout_flags_monthly missing columns: {missing}")
    d = df.copy()
    d["ItemCode"] = pd.to_numeric(d["ItemCode"], errors="coerce")
    d["YM"] = pd.to_numeric(d["YM"], errors="coerce")
    d["StockOut_Flag"] = pd.to_numeric(d["StockOut_Flag"], errors="coerce")
    bad = d[["ItemCode", "YM", "StockOut_Flag"]].isna().any(axis=1)
    if bad.any():
        raise ContractError(f"{int(bad.sum())} rows with non-numeric ItemCode / YM / StockOut_Flag")
    d = d.astype({"ItemCode": int, "YM": int})
    if not d["YM"].mod(100).between(1, 12).all():
        raise ContractError("YM must be YYYYMM")
    if not d["StockOut_Flag"].isin([0, 1]).all():
        raise ContractError("StockOut_Flag must be 0 or 1")
    d["StockOut_Flag"] = d["StockOut_Flag"].astype(int)
    if d.duplicated(["ItemCode", "YM"]).any():
        raise ContractError("duplicate ItemCode x YM rows")
    warnings = []
    open_months = d["YM"] > last_closed_calendar_month(today)
    if open_months.any():                     # a month that has not ended cannot have a final flag
        warnings.append(f"dropped {int(open_months.sum())} rows for months not yet closed "
                        f"({sorted(d.loc[open_months, 'YM'].unique())})")
        d = d[~open_months]
    return d[[c for c in FLAG_REQUIRED + FLAG_OPTIONAL if c in d.columns]].reset_index(drop=True), warnings


def load_flags(path: Path | None = None, today: date | None = None, quiet: bool = False) -> pd.DataFrame | None:
    """Flags from the stock-out system, or None if the file does not exist / STOCKOUT_FLAGS=off."""
    if os.environ.get("STOCKOUT_FLAGS", "on").lower() == "off":
        return None
    path = Path(path or FLAGS_PATH)
    if not path.exists():
        return None
    flags, warnings = validate_flags(pd.read_csv(path), today)
    if not quiet:
        for w in warnings:
            print(f"[stockout-link] WARNING: {w}")
    return flags


def apply_flags(supply: pd.DataFrame, flags: pd.DataFrame | None) -> pd.DataFrame:
    """Overwrite supply_monthly's Hindsight_StockOut_Flag with the stock-out system's flag where
    it has one. Adds StockOut_Flag_Source = stockout_system | cover_rule."""
    out = supply.copy()
    out["StockOut_Flag_Source"] = "cover_rule"
    if flags is None or flags.empty:
        return out
    f = flags[["ItemCode", "YM", "StockOut_Flag"]].rename(columns={"YM": "Time_Index"})
    out = out.merge(f, on=["ItemCode", "Time_Index"], how="left")
    has = out["StockOut_Flag"].notna()
    out.loc[has, "Hindsight_StockOut_Flag"] = out.loc[has, "StockOut_Flag"].astype(int)
    out.loc[has, "StockOut_Flag_Source"] = "stockout_system"
    return out.drop(columns="StockOut_Flag")


def flags_summary(supply: pd.DataFrame) -> dict:
    src = supply.get("StockOut_Flag_Source")
    if src is None:
        return {"source": "cover_rule"}
    n = int((src == "stockout_system").sum())
    out = {"source": "stockout_system" if n else "cover_rule",
           "rows_from_stockout_system": n, "rows_from_cover_rule": int((src == "cover_rule").sum())}
    if n and FLAGS_PATH.exists():
        from .data_prep import sha256_file
        out.update(flags_file=str(FLAGS_PATH), flags_sha256=sha256_file(FLAGS_PATH))
    return out


# =============================================================================
# 1. forecast_horizon_latest  (forecast -> stock-out system)
# =============================================================================
def check_forecast_for_stockout(fc: pd.DataFrame, today: date | None = None,
                                max_lag: int = MAX_ORIGIN_LAG) -> dict:
    """Validate a published forecast before stock projection. Raises ContractError if unusable.
    Returns {"origin", "run_id", "lag_months", "warnings"}."""
    missing = [c for c in FORECAST_REQUIRED if c not in fc.columns]
    if missing:
        raise ContractError(f"forecast_horizon_latest missing columns {missing} - publish a Forecast_Net "
                            f"production run (python -m Forecast_Net.publish)")
    runs = fc["Run_ID"].dropna().unique()
    if len(runs) != 1:
        raise ContractError(f"forecast file mixes {len(runs)} runs: {list(runs)[:5]}")
    origins = fc["History_Base_Month"].dropna().astype(str).unique()
    if len(origins) != 1:
        raise ContractError(f"forecast file mixes origins: {list(origins)}")
    origin = int(origins[0].replace("-", ""))
    if fc.duplicated(["ItemCode", "Horizon"]).any():
        raise ContractError("duplicate ItemCode x Horizon rows")
    dq = pd.to_numeric(fc["Demand_Qty"], errors="coerce")
    if dq.isna().any() or (dq < 0).any():
        raise ContractError(f"{int(dq.isna().sum() + (dq < 0).sum())} rows with missing/negative Demand_Qty")
    closed = last_closed_calendar_month(today)
    lag = (closed // 100 - origin // 100) * 12 + (closed % 100 - origin % 100)
    if lag > max_lag:
        raise ContractError(f"forecast origin {origin} is {lag} months behind the last closed month {closed} "
                            f"(max {max_lag}). Re-extract sales.csv, run production and publish.")
    warnings = []
    if lag > 0:
        warnings.append(f"forecast origin {origin} is {lag} month(s) behind the last closed month {closed}; "
                        f"accepted until month {_ym_add(closed, max_lag - lag + 1)} closes")
    return {"origin": origin, "run_id": str(runs[0]), "lag_months": lag, "warnings": warnings}


# =============================================================================
def _check(args) -> int:
    ok = True
    print(f"== forecast -> stock-out: {FORECAST_PATH}")
    if FORECAST_PATH.exists():
        try:
            r = check_forecast_for_stockout(pd.read_csv(FORECAST_PATH))
            print(f"   OK  run {r['run_id']}, origin {r['origin']}, lag {r['lag_months']} month(s)")
            for w in r["warnings"]:
                print(f"   WARNING: {w}")
        except ContractError as e:
            ok = False
            print(f"   FAIL {e}")
    else:
        ok = False
        print("   FAIL file not found - python -m Forecast_Net.publish")

    print(f"== stock-out -> forecast: {FLAGS_PATH}")
    try:
        flags = load_flags()
    except ContractError as e:
        print(f"   FAIL {e}")
        return 1
    if flags is None:
        print("   not present - forecast uses its own cover rule (cover < 0.25 months)")
        return 0 if ok else 1
    print(f"   OK  {len(flags)} rows, {flags.ItemCode.nunique()} SKUs, months {flags.YM.min()}..{flags.YM.max()}, "
          f"stock-out rate {flags.StockOut_Flag.mean():.1%}")
    sp = C.ROOT / "data" / "supply_monthly.csv"
    if sp.exists():
        sup = pd.read_csv(sp, usecols=["ItemCode", "Time_Index", "Hindsight_StockOut_Flag"])
        m = flags.merge(sup, left_on=["ItemCode", "YM"], right_on=["ItemCode", "Time_Index"])
        if len(m):
            a, b = m.StockOut_Flag, m.Hindsight_StockOut_Flag
            print(f"   vs cover rule on {len(m)} shared SKU-months: agree {(a == b).mean():.1%}; "
                  f"system-only stock-outs {int(((a == 1) & (b == 0)).sum())}, "
                  f"rule-only stock-outs {int(((a == 0) & (b == 1)).sum())}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check"])
    args = ap.parse_args(argv)
    sys.exit(_check(args))


if __name__ == "__main__":
    main()
