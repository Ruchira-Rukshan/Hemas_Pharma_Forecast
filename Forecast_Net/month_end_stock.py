"""Month-end warehouse and distributor stock, the input for the month-end stock features.

Source: the Databricks feed pharma_test.frctest.sales_forecast_input (v1 or v2), or its
monthly frozen copy sales_forecast_input_latest. In that feed the stock columns are the
stock at the END of the month (sales.csv carries OPENING stock instead).

    python -m Forecast_Net.month_end_stock --source data/dw_exports/sales_forecast_input.xlsx

writes data/month_end_stock.csv (ItemCode, YM, WH_End_Qty, DB_End_Qty) and a .json stamp.
prepare_history() merges it into the history, only for months <= the cutoff, so a later
month in the file can never reach training.

Experiment that justified it: EXPERIMENTS_DW_FEATURES_2026-12-15.md (E1).
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config as C

COLS = ["ItemCode", "YM", "WH_End_Qty", "DB_End_Qty"]


def _read(source: Path) -> pd.DataFrame:
    if source.suffix.lower() in (".xlsx", ".xls"):
        return pd.read_excel(source)
    if source.suffix.lower() == ".parquet":
        return pd.read_parquet(source)
    return pd.read_csv(source, low_memory=False)


def from_feed(df: pd.DataFrame) -> pd.DataFrame:
    """sales_forecast_input rows -> ItemCode, YM, WH_End_Qty, DB_End_Qty."""
    low = {c.lower(): c for c in df.columns}
    need = ["year", "monthno", "itemcode", "available_primary_inventory_qty", "distributor_inventory_qty"]
    missing = [c for c in need if c not in low]
    if missing:
        raise ValueError(f"source is not sales_forecast_input: missing columns {missing}")
    out = pd.DataFrame({
        "ItemCode": pd.to_numeric(df[low["itemcode"]], errors="coerce"),
        "YM": pd.to_numeric(df[low["year"]], errors="coerce") * 100 + pd.to_numeric(df[low["monthno"]], errors="coerce"),
        "WH_End_Qty": pd.to_numeric(df[low["available_primary_inventory_qty"]], errors="coerce"),
        "DB_End_Qty": pd.to_numeric(df[low["distributor_inventory_qty"]], errors="coerce"),
    })
    if out[["ItemCode", "YM"]].isna().any().any():
        raise ValueError("null ItemCode or month in source")
    out = out.astype({"ItemCode": int, "YM": int})
    if out.duplicated(["ItemCode", "YM"]).any():
        raise ValueError("duplicate ItemCode x month rows in source")
    if (out[["WH_End_Qty", "DB_End_Qty"]] < 0).any().any():
        raise ValueError("negative stock in source")
    return out.sort_values(["ItemCode", "YM"]).reset_index(drop=True)


def build(source: Path, out: Path = C.MONTH_END_STOCK_PATH) -> dict:
    from .data_prep import sha256_file
    d = from_feed(_read(source))
    out.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(out, index=False)
    meta = {"file": str(out), "sha256": sha256_file(out), "source": str(source),
            "source_sha256": sha256_file(source), "rows": len(d), "products": int(d.ItemCode.nunique()),
            "first_month": int(d.YM.min()), "last_month": int(d.YM.max()),
            "built_at_utc": datetime.now(timezone.utc).isoformat(),
            "note": "stock at the END of month YM; used as features only for months <= cutoff"}
    Path(str(out) + ".json").write_text(json.dumps(meta, indent=2))
    return meta


def load_month_end_stock(path: Path | None = None) -> pd.DataFrame | None:
    path = Path(path or C.MONTH_END_STOCK_PATH)
    if not path.exists():
        return None
    d = pd.read_csv(path)
    missing = [c for c in COLS if c not in d.columns]
    if missing:
        raise ValueError(f"{path} missing columns {missing}")
    return d[COLS].astype({"ItemCode": int, "YM": int})


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build data/month_end_stock.csv from sales_forecast_input")
    ap.add_argument("--source", required=True, help="sales_forecast_input export (.xlsx / .csv / .parquet)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    print(json.dumps(build(Path(a.source), Path(a.out) if a.out else C.MONTH_END_STOCK_PATH), indent=2))


if __name__ == "__main__":
    main()
