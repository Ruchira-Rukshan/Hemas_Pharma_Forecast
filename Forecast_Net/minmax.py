"""Min / max (reorder point / order-up-to) suggestions for small C-class SKUs.

    python -m Forecast_Net.minmax --origin 202610      # -> Forecast_Net/outputs/minmax/*.csv + .xlsx

C-class SKUs (last 5 % of volume) cannot be forecast precisely by any method (> 100 % WAPE), so
they are managed with stock levels instead of point forecasts:

    W   = lead time (months) + 1 review month, capped at 6
    Min = MULTIPLIER x sales forecast over the next W months        (reorder point)
    Max = Min + average monthly forecast over those W months         (order-up-to)
    Position = warehouse + QC + distributor stock at the start of the first forecast month
               + receipts booked in that month + confirmed deliveries (ToBeGRNs) due within W
    Position < Min -> order (Max - Position)

MULTIPLIER = 1.8 was chosen on DEV origins 2025-07..2026-01 (active C-class SKUs, windows without
stock-outs, supply-team lead times): the lowest multiple at which demand over the window stayed <= Min
in >= 90 % of cases at EVERY origin (overall 92.6 %, worst origin 90.8 %). With estimated lead times it
was 1.7. Not yet checked on an untouched period.
Lead time: data/lead_time_master.csv if present, else contract->receipt estimate, else 3 months.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from .data_prep import active_skus, load_sales

MULTIPLIER = 1.8          # re-chosen with the supply-team lead times (LeadTime.csv)
REVIEW_MONTHS = 1
MAX_WINDOW = 6
DEFAULT_LEAD_MONTHS = 3
EXCESS_MONTHS = 12          # position above Max + this many months of demand -> flag excess


def lead_months(skus, data_dir=None) -> pd.Series:
    data_dir = data_dir or C.DATA_DIR
    lt = pd.read_csv(data_dir / "lead_times_estimated.csv").set_index("ItemCode")
    est = np.ceil(lt["Contract_to_GRN_Median_Days"] / 30.4)
    out = pd.Series(est.reindex(skus).values, index=skus)
    src = pd.Series(np.where(out.notna(), "estimate", "default"), index=skus)
    master = data_dir / "lead_time_master.csv"
    if master.exists():
        m = pd.read_csv(master).set_index("ItemCode")["Lead_Time_Months"]
        has = out.index.isin(m.index)
        out[has] = m.reindex(out.index[has]).values
        src[has] = "master"
    return out.fillna(DEFAULT_LEAD_MONTHS).clip(lower=1).astype(int), src


def incoming(raw_dir: Path, skus, months: list[str]) -> pd.DataFrame:
    """Units arriving per forecast month: receipts booked in month 0 + ToBeGRNs by due month
    (overdue / due in month 0 -> month 1). Columns 0..len(months)-1."""
    m0 = pd.Period(months[0], "M")
    gr = pd.read_csv(raw_dir / "PrimaryGRN.csv", low_memory=False)
    for c in ("ItemCode", "Qty"):
        gr[c] = pd.to_numeric(gr[c], errors="coerce")
    gr = gr.dropna(subset=["ItemCode", "Qty"]).astype({"ItemCode": int})
    gr["DocDate"] = pd.to_datetime(gr.DocDate)
    booked = gr[gr.DocDate.dt.to_period("M") == m0].groupby("ItemCode").Qty.sum()
    tb = pd.read_csv(raw_dir / "ToBeGRNs.csv")
    for c in ("ItemCode", "OpenQty"):
        tb[c] = pd.to_numeric(tb[c], errors="coerce")
    tb = tb.dropna(subset=["ItemCode", "OpenQty"]).astype({"ItemCode": int})
    tb = tb[tb.UnitOfMeasure.astype(str).str.strip().str.upper() == "EA"].copy()
    per = pd.to_datetime(tb.DeliveryDate).dt.to_period("M")
    idx = {m: i for i, m in enumerate(months)}
    tb["slot"] = [max(1, idx.get(str(p), 1 if p <= m0 else 99)) for p in per]
    arr = tb[tb.slot < len(months)].pivot_table(index="ItemCode", columns="slot", values="OpenQty", aggfunc="sum")
    arr = arr.reindex(index=skus, columns=range(len(months))).fillna(0.0).astype(float)
    arr[0] = arr[0] + booked.reindex(skus).fillna(0.0).astype(float)
    return arr


def compute(fc: pd.DataFrame, sales: pd.DataFrame, raw_dir: Path, months: list[str],
            skus: list[int], lead: pd.Series, multiplier: float = MULTIPLIER) -> pd.DataFrame:
    f = fc.pivot_table(index="ItemCode", columns="Forecast_Month", values="Forecast_Qty")[months].reindex(skus)
    first = int(months[0].replace("-", ""))
    op = sales[sales.Time_Index == first].set_index("ItemCode")
    stock = (op["Available_Primary_Inventory_Qty"].clip(lower=0) + op.get("Inspection_Stock_Qty", 0)
             + op["Distributor_Inventory_Qty"].clip(lower=0)).reindex(skus).fillna(0)
    arr = incoming(raw_dir, skus, months)
    rows = []
    for k in skus:
        W = int(min(MAX_WINDOW, lead[k] + REVIEW_MONTHS))
        fw = f.loc[k, months[:W]].clip(lower=0)
        mn = multiplier * fw.sum()
        mx = mn + fw.mean()
        inc = arr.loc[k, list(range(W))].sum()
        pos = stock[k] + inc
        avg = max(fw.mean(), 1e-9)
        if pos < mn:
            act, qty = "ORDER up to Max", mx - pos
        elif pos > mx + EXCESS_MONTHS * avg:
            act, qty = "EXCESS stock - do not order", 0.0
        else:
            act, qty = "OK", 0.0
        rows.append(dict(ItemCode=k, Lead_Time_Months=int(lead[k]), Window_Months=W,
                         Forecast_Window=round(fw.sum()), Min=round(mn), Max=round(mx),
                         Stock_Now=round(stock[k]), Incoming_In_Window=round(inc), Position=round(pos),
                         Months_Of_Cover=round(pos / avg, 1), Action=act, Order_Qty=round(max(qty, 0))))
    return pd.DataFrame(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--origin", type=int, default=None)
    ap.add_argument("--raw", default=str(C.RAW_SUPPLY_DIR))
    a = ap.parse_args(argv)
    from .exceptions import latest_run
    run_dir, man, fc = latest_run(a.origin)
    months = list(man["forecast_months"])
    m1 = fc[fc.Horizon == "M+1"].set_index("ItemCode")
    if "ABC_Class" not in m1:
        sys.exit("forecast file has no ABC_Class column - rerun production with the current code")
    keep = (m1.ABC_Class == "C") & (m1.Used_Model != "COLD_START")
    if "Product_Segment" in m1:          # the 1.8 multiplier was validated on established products only
        keep &= m1.Product_Segment == "Established"
    skus = sorted(m1[keep].index)
    if C.ACTIVE_ONLY:
        act = active_skus()
        skus = [k for k in skus if k in act]
    sales = load_sales()
    lead, src = lead_months(skus)
    out = compute(fc, sales, Path(a.raw), months, skus, lead)
    out["Lead_Time_Source"] = out.ItemCode.map(src)
    from .feed import read_table
    names = read_table(C.AGENCY_MAP_PATH).set_index("Code")["Name"]
    out.insert(1, "Product", out.ItemCode.map(names))
    out["Reliability"] = out.ItemCode.map(m1["Reliability"]) if "Reliability" in m1 else ""
    order = {"ORDER up to Max": 0, "EXCESS stock - do not order": 1, "OK": 2}
    out = out.assign(_o=out.Action.map(order)).sort_values(["_o", "Order_Qty"], ascending=[True, False]).drop(columns="_o")

    dest = C.OUTPUT_ROOT / "minmax"
    dest.mkdir(parents=True, exist_ok=True)
    stem = f"minmax_C_class_{man['origin']}"
    out.to_csv(dest / f"{stem}.csv", index=False)
    meta = {"source_run": run_dir.name, "forecast_sha256": man["forecast_sha256"], "multiplier": MULTIPLIER,
            "skus": len(out), "actions": out.Action.value_counts().to_dict(),
            "order_units_total": int(out.Order_Qty.sum())}
    (dest / f"{stem}.json").write_text(json.dumps(meta, indent=2))
    write_excel(out, meta, dest / f"{stem}.xlsx")
    print(json.dumps(meta, indent=2))
    print(f"[minmax] -> {dest / stem}.csv and .xlsx")


def write_excel(out: pd.DataFrame, meta: dict, path: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    F = lambda **k: Font(name="Arial", **{"size": 10, **k})
    HDR = PatternFill("solid", start_color="1F4E78")
    FILL = {"ORDER up to Max": "FCE4D6", "EXCESS stock - do not order": "DDEBF7", "OK": "E2EFDA"}
    wb = Workbook()
    ws = wb.active
    ws.title = "Read Me"
    ws.column_dimensions["A"].width = 115
    txt = ["Min / max suggestions - small (C-class) active SKUs",
           f"Forecast run {meta['source_run']}. Multiplier {meta['multiplier']}.",
           "",
           "Min (reorder point) = 1.8 x sales forecast over (lead time + 1 month). Max = Min + 1 month of forecast.",
           "Position = warehouse + QC + distributor stock + receipts booked this month + confirmed deliveries in the window.",
           "Position below Min -> order up to Max. Far above Max -> excess stock.",
           "",
           "Why 1.8: on dev data (2025-07..2026-01, supply-team lead times) it is the lowest multiple where demand stayed",
           "within Min in at least 90% of cases at every origin (overall 92.6%). Not yet checked on an untouched period.",
           "Lead times from data/lead_time_master.csv (LeadTime.csv); 0 = local supply within the month (treated as 1).",
           "Pack sizes / MOQ are not applied."]
    for i, t in enumerate(txt, 1):
        ws.cell(row=i, column=1, value=t).font = F(bold=(i == 1), size=14 if i == 1 else 10)
    wd = wb.create_sheet("Min-Max")
    cols = list(out.columns)
    widths = {"Product": 16, "Action": 26, "Lead_Time_Source": 12}
    for j, c in enumerate(cols, 1):
        x = wd.cell(row=1, column=j, value=c.replace("_", " "))
        x.font = F(bold=True, color="FFFFFF")
        x.fill = HDR
        x.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
        wd.column_dimensions[L(j)].width = widths.get(c, 11)
    wd.row_dimensions[1].height = 32
    for i, r in enumerate(out.itertuples(index=False), 2):
        for j, v in enumerate(r, 1):
            if isinstance(v, (np.integer,)):
                v = int(v)
            elif isinstance(v, (np.floating,)):
                v = float(v)
            x = wd.cell(row=i, column=j, value=v)
            x.font = F()
            if cols[j - 1] in ("Forecast_Window", "Min", "Max", "Stock_Now", "Incoming_In_Window", "Position", "Order_Qty"):
                x.number_format = "#,##0"
        wd.cell(row=i, column=cols.index("Action") + 1).fill = PatternFill("solid", start_color=FILL.get(r.Action, "FFFFFF"))
    n = len(out)
    wd.freeze_panes = "C2"
    wd.auto_filter.ref = f"A1:{L(len(cols))}{n + 1}"
    ss = wb.create_sheet("Summary", 1)
    ss["A1"] = "Summary (formulas over the Min-Max sheet)"
    ss["A1"].font = F(bold=True, size=13)
    ac, oq = L(cols.index("Action") + 1), L(cols.index("Order_Qty") + 1)
    for j, h in enumerate(["Action", "SKUs", "Order units"], 1):
        x = ss.cell(row=3, column=j, value=h)
        x.font = F(bold=True, color="FFFFFF")
        x.fill = HDR
    for k, a in enumerate(FILL, 4):
        ss.cell(row=k, column=1, value=a).fill = PatternFill("solid", start_color=FILL[a])
        ss.cell(row=k, column=2, value=f"=COUNTIF('Min-Max'!${ac}$2:${ac}${n + 1},A{k})")
        ss.cell(row=k, column=3, value=f"=SUMIF('Min-Max'!${ac}$2:${ac}${n + 1},A{k},'Min-Max'!${oq}$2:${oq}${n + 1})")
        ss.cell(row=k, column=3).number_format = "#,##0"
    ss.column_dimensions["A"].width = 28
    from .io_utils import save_workbook
    save_workbook(wb, path)


if __name__ == "__main__":
    main()
