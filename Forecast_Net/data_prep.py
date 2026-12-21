"""Load and validate sales.csv; decide which months are closed; trim to a cutoff.

Python-side handling of the SQL issues found in the extract:
  * partial current month  -> excluded by detect_last_closed()
  * Secondary_Sales_Qty == Invoice_Qty in the new extract -> never used as the
    target; the target is config.TARGET_COL. The legacy file written for the old
    pipeline carries a Target_Source_Col stamp so the old code can verify it.
  * integer-division truncation -> < 1 unit per value, tolerated (fix in SQL).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ym_to_t(ym: int) -> int:
    return (ym // 100) * 12 + ym % 100 - 1


def t_to_ym(t: int) -> int:
    return (t // 12) * 100 + t % 12 + 1


def ym_label(ym: int) -> str:
    return f"{ym // 100}-{ym % 100:02d}"


def load_focus(path: Path | None = None, sales: pd.DataFrame | None = None) -> list[int]:
    """Products for the closed-month check and the dev / final scores.
    Default: active products (C.FOCUS_SOURCE == "active"). A path, or FORECAST_FOCUS=file, reads a fixed list."""
    if path is None and C.FOCUS_SOURCE != "file":
        codes = sorted(active_skus(sales))
        if not codes:
            raise ValueError("No active products (Statusnumber 1) in the sales feed")
        return codes
    path = Path(path or C.FOCUS_PATH)
    from .feed import read_table
    f = read_table(path)
    if "Code" not in f.columns and "ItemCode" in f.columns:      # Databricks table forecast_focus_items
        f = f.rename(columns={"ItemCode": "Code"})
    if "Code" not in f.columns:
        raise ValueError(f"{path} has no 'Code' column")
    codes = pd.to_numeric(f["Code"], errors="coerce").dropna().astype(int)
    if codes.empty:
        raise ValueError("Focus SKU list is empty")
    return sorted(codes.unique().tolist())


def active_skus(sales: pd.DataFrame | None = None) -> set[int]:
    """SKUs whose CURRENT status is Active (Statusnumber == 1). Today's snapshot: use for scope only."""
    sales = load_sales() if sales is None else sales
    if "Statusnumber" not in sales.columns:
        return set(sales["ItemCode"].unique())
    last = sales.sort_values("YM").groupby("ItemCode")["Statusnumber"].last()
    return set(last[last == 1].index.astype(int))


def load_sales(path: Path = C.SALES_PATH) -> pd.DataFrame:
    """Read the raw extract and enforce the data contract (all months, all SKUs).

    Accepts the old sales.csv or a Databricks sales_forecast_input_v2 export (csv/parquet/xlsx);
    a v2 export is mapped to the sales.csv columns by feed.to_sales_contract.
    """
    from .feed import is_v2, read_table, to_sales_contract
    df = read_table(path)
    if is_v2(df):
        df = to_sales_contract(df)
    missing = [c for c in C.REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"sales extract missing columns: {missing}")
    for c in ["Year", "MonthNo", "ItemCode", C.TARGET_COL]:
        v = pd.to_numeric(df[c], errors="coerce")
        if v.isna().any():
            raise ValueError(f"{int(v.isna().sum())} null/non-numeric values in {c}")
        if np.isinf(v).any():
            raise ValueError(f"infinite values in {c}")
        df[c] = v
    if not df["MonthNo"].between(1, 12).all():
        raise ValueError("MonthNo outside 1..12")
    df["Year"] = df["Year"].astype(int)
    df["MonthNo"] = df["MonthNo"].astype(int)
    df["ItemCode"] = df["ItemCode"].astype(int)
    df["YM"] = df["Year"] * 100 + df["MonthNo"]
    df["t"] = df["Year"] * 12 + df["MonthNo"] - 1
    if df.duplicated(["ItemCode", "YM"]).any():
        raise ValueError("duplicate ItemCode x month rows in sales extract")
    months = sorted(df["t"].unique())
    holes = sorted(set(range(months[0], months[-1] + 1)) - set(months))
    if holes:
        raise ValueError(f"missing months in extract: {[t_to_ym(t) for t in holes]}")
    return df


def detect_last_closed(df: pd.DataFrame, focus: list[int], today: date | None = None,
                       strict: bool = True, cap: bool = True) -> tuple[int, list[str]]:
    """Latest fully closed month, plus human-readable notes on anything excluded.

    Rule 1: the current calendar month (and anything later) is never closed.
    Rule 2: months after C.MAX_TRAIN_MONTH are held out for testing (cap=False only for scoring).
    Rule 3: the latest remaining month must look complete in volume terms.
    """
    today = today or date.today()
    current_ym = today.year * 100 + today.month
    notes = []
    fx = df[df["ItemCode"].isin(focus)]
    tot = fx.groupby("YM")[C.TARGET_COL].sum().sort_index()
    open_months = [m for m in tot.index if m >= current_ym]
    if open_months:
        notes.append(f"excluded open/current month(s) {open_months} (today={today.isoformat()})")
    tot = tot[tot.index < current_ym]
    if cap and C.MAX_TRAIN_MONTH and tot.index.max() > C.MAX_TRAIN_MONTH:
        held = [int(m) for m in tot.index if m > C.MAX_TRAIN_MONTH]
        notes.append(f"held out month(s) {held} for testing (FORECAST_MAX_MONTH={C.MAX_TRAIN_MONTH})")
        tot = tot[tot.index <= C.MAX_TRAIN_MONTH]
    last = int(tot.index.max())
    prev = tot.iloc[-7:-1]
    ratio = tot.iloc[-1] / prev.median() if len(prev) and prev.median() > 0 else 1.0
    if ratio < C.PARTIAL_MONTH_RATIO and not strict:
        notes.append(f"SKIPPED partial month {last} ({ratio:.0%} of normal volume) - re-extract sales.csv")
        print(f"[data] WARNING: month {last} looks partial ({ratio:.0%}); using months before it. Re-extract sales.csv.")
        tot = tot.iloc[:-1]
        last = int(tot.index.max())
        prev = tot.iloc[-7:-1]
        ratio = tot.iloc[-1] / prev.median() if len(prev) and prev.median() > 0 else 1.0
    if ratio < C.PARTIAL_MONTH_RATIO:
        raise ValueError(
            f"month {last} has only {ratio:.0%} of normal volume - looks partial. "
            f"Re-extract, or pass an explicit --last-closed if the drop is real.")
    notes.append(f"last closed month = {last} (volume {ratio:.0%} of prior 6-month median)")
    return last, notes


def prepare_history(cutoff: int, last_closed: int | None = None, today: date | None = None,
                    sales_path: Path = C.SALES_PATH, focus_path: Path | None = None,
                    codes: list[int] | None = None):
    """History with target column `y` (negatives -> 0), rows <= cutoff only.

    `codes` given -> exactly those products (production scope); otherwise the focus list
    (kept for the validated dev / final runs).
    Returns (history_df, product_list, info_dict).
    """
    raw = load_sales(sales_path)
    focus = sorted(int(c) for c in codes) if codes is not None else load_focus(focus_path, raw)
    auto_last, notes = detect_last_closed(raw, focus, today, strict=False)
    if last_closed is None:
        last_closed = auto_last
    elif last_closed > auto_last:
        raise ValueError(f"--last-closed {last_closed} is later than the detected closed month {auto_last}")
    if cutoff > last_closed:
        raise ValueError(f"cutoff {cutoff} is after the last closed month {last_closed}")

    h = raw[raw["ItemCode"].isin(focus) & (raw["YM"] <= cutoff)].copy()
    h = h.sort_values(["ItemCode", "t"]).reset_index(drop=True)
    neg = int((h[C.TARGET_COL] < 0).sum())
    h["y"] = h[C.TARGET_COL].clip(lower=0).astype(float)
    gaps = h.groupby("ItemCode")["t"].agg(lambda s: (s.max() - s.min() + 1) - len(s))
    if (gaps > 0).any():
        raise ValueError(f"focus SKUs with month gaps (lags unsafe): {gaps[gaps > 0].index[:10].tolist()}")
    # Month-end stock (Databricks feed). h holds months <= cutoff only, so later months in the file never enter.
    from .month_end_stock import load_month_end_stock
    me = None if "WH_End_Qty" in h.columns else load_month_end_stock()   # v2 feed carries it itself
    me_info = None
    if "WH_End_Qty" in h.columns:
        at_cut = h[h["YM"] == cutoff]
        me_info = {"file": f"in sales feed {Path(sales_path).name}", "sha256": sha256_file(Path(sales_path)),
                   "first_month": int(h["YM"].min()), "last_month": int(h["YM"].max()),
                   "coverage_at_cutoff": round(float(at_cut["WH_End_Qty"].notna().mean()), 4) if len(at_cut) else None}
    if me is not None:
        h = h.merge(me, on=["ItemCode", "YM"], how="left")
        at_cut = h[h["YM"] == cutoff]
        me_info = {"file": str(C.MONTH_END_STOCK_PATH), "sha256": sha256_file(C.MONTH_END_STOCK_PATH),
                   "first_month": int(me["YM"].min()), "last_month": int(me["YM"].max()),
                   "coverage_at_cutoff": round(float(at_cut["WH_End_Qty"].notna().mean()), 4) if len(at_cut) else None}
    info = {
        "sales_file": str(sales_path), "sales_sha256": sha256_file(Path(sales_path)),
        **_focus_info(focus_path, focus),
        "target_col": C.TARGET_COL, "target_negative_rows_clipped_to_0": neg,
        "cutoff": cutoff, "last_closed": last_closed, "closed_month_notes": notes,
        "focus_skus": len(focus), "focus_skus_with_history": int(h["ItemCode"].nunique()),
        "focus_skus_without_history": sorted(set(focus) - set(h["ItemCode"])),
        "first_month": int(h["YM"].min()), "rows": int(len(h)),
        "month_end_stock": me_info,
    }
    return h, focus, info


def _focus_info(focus_path, focus: list[int]) -> dict:
    """What the product list was, for the run manifest."""
    if focus_path is None and C.FOCUS_SOURCE != "file":
        h = hashlib.sha256(",".join(map(str, focus)).encode()).hexdigest()
        return {"focus_file": "active products (Statusnumber 1) in the sales feed", "focus_sha256": h}
    p = Path(focus_path or C.FOCUS_PATH)
    return {"focus_file": str(p), "focus_sha256": sha256_file(p)}


def actuals_for(months: list[int], last_closed: int | None = None, today: date | None = None) -> pd.DataFrame:
    """Closed actuals (ItemCode, YM, actual) for scoring. Opens future months only here."""
    raw = load_sales()
    focus = load_focus(sales=raw)
    auto_last, _ = detect_last_closed(raw, focus, today, strict=False, cap=False)   # scoring, not training
    last_closed = min(last_closed or auto_last, auto_last)
    months = [m for m in months if m <= last_closed]
    a = raw[raw["ItemCode"].isin(focus) & raw["YM"].isin(months)][["ItemCode", "YM", C.TARGET_COL]]
    return a.rename(columns={C.TARGET_COL: "actual"}).assign(actual=lambda d: d["actual"].clip(lower=0))


TEST_ACTUALS_COLS = ["ItemCode", "Year", "MonthNo", C.TARGET_COL]


def load_test_actuals(path: Path) -> pd.DataFrame:
    """A month delivered early (e.g. November 2026 as an Excel sheet) for TESTING only.
    Never merged into sales.csv and never read by prepare_history / production.
    Returns the raw rows plus YM, t and `actual` (target clipped at 0, same as actuals_for)."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        book = pd.read_excel(path, sheet_name=None)
        sheets = [d for d in book.values() if set(TEST_ACTUALS_COLS) <= set(d.columns)]
        if len(sheets) != 1:
            raise ValueError(f"{path.name}: expected exactly one sheet with columns {TEST_ACTUALS_COLS}, "
                             f"found {len(sheets)}")
        d = sheets[0].copy()
    else:
        d = pd.read_csv(path, low_memory=False)
    missing = [c for c in TEST_ACTUALS_COLS if c not in d.columns]
    if missing:
        raise ValueError(f"{path.name} missing columns {missing}")
    for c in TEST_ACTUALS_COLS:
        v = pd.to_numeric(d[c], errors="coerce")
        if v.isna().any():
            raise ValueError(f"{path.name}: {int(v.isna().sum())} null/non-numeric values in {c}")
        d[c] = v
    d = d.astype({"ItemCode": int, "Year": int, "MonthNo": int})
    d["YM"] = d["Year"] * 100 + d["MonthNo"]
    d["t"] = d["Year"] * 12 + d["MonthNo"] - 1
    if d.duplicated(["ItemCode", "YM"]).any():
        raise ValueError(f"{path.name}: duplicate ItemCode x month rows")
    d["actual"] = d[C.TARGET_COL].clip(lower=0)
    return d


def write_legacy_file(cutoff: int, out_path: Path, last_closed: int | None = None) -> dict:
    """Training/inference input for the OLD pipeline (train_local.py, run_monthly_cycle.py).

    The old code uses `Secondary_Sales_Qty` as its internal sales-column name in
    ~80 places. Here that column is filled from TARGET_COL (negatives -> 0) and the
    file is stamped with Target_Source_Col so the old code can refuse anything else.
    All SKUs are kept (the old code filters to focus SKUs itself).
    """
    raw = load_sales()
    focus = load_focus(sales=raw)
    auto_last, notes = detect_last_closed(raw, focus, strict=False)
    last_closed = last_closed or auto_last
    if cutoff > last_closed:
        raise ValueError(f"cutoff {cutoff} is after the last closed month {last_closed}")
    d = raw[raw["YM"] <= cutoff].drop(columns=["YM", "t"]).copy()
    d["Secondary_Sales_Qty"] = d[C.TARGET_COL].clip(lower=0)
    d["Target_Source_Col"] = C.TARGET_COL
    if "Statusnumber" in d.columns:            # snapshot status, not as-of -> leak risk
        d = d.drop(columns=["Statusnumber"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(out_path, index=False, compression="gzip" if str(out_path).endswith(".gz") else None)
    meta = {"legacy_file": str(out_path), "sha256": sha256_file(out_path), "rows": len(d),
            "cutoff": cutoff, "target_source_col": C.TARGET_COL, "notes": notes}
    Path(str(out_path) + ".json").write_text(json.dumps(meta, indent=2))
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the stamped legacy training file from sales.csv")
    ap.add_argument("--cutoff", type=int, required=True, help="last month to include, e.g. 202607 or 202610")
    ap.add_argument("--out", default=None)
    ap.add_argument("--last-closed", type=int, default=None)
    a = ap.parse_args(argv)
    out = Path(a.out) if a.out else C.DATA_DIR / f"legacy_history_{a.cutoff}.csv.gz"
    print(json.dumps(write_legacy_file(a.cutoff, out, a.last_closed), indent=2))


if __name__ == "__main__":
    main()
