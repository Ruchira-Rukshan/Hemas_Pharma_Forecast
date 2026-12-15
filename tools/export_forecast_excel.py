"""Planner Excel of the latest production forecast (all focus SKUs).

    python tools/export_forecast_excel.py               # latest production run
    python tools/export_forecast_excel.py --origin 202610

Sheets: Read Me | Summary (formulas) | Next month (one row per SKU, with context) | 6 months
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as L

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import config as C                         # noqa: E402
from Forecast_Net.data_prep import load_sales, sha256_file    # noqa: E402

FONT = "Arial"
HDR = PatternFill("solid", start_color="1F4E78")
REL_FILL = {"High": "C6EFCE", "Medium": "FFF2CC", "Low": "F8CBAD"}
STATUS = {1: "Active", 2: "To be discontinued", 3: "Temp. discontinued", 4: "Discontinued/other"}


def F(**k):
    return Font(name=FONT, **{"size": 10, **k})


def pick_run(origin):
    runs = sorted((C.OUTPUT_ROOT / "production").glob(f"production_{origin or '*'}_*/manifest.json"))
    runs = [r for r in runs if json.loads(r.read_text()).get("status") == "COMMITTED"]
    if not runs:
        sys.exit("no committed production run found")
    man = json.loads(runs[-1].read_text())
    f = runs[-1].parent / man["forecast_file"]
    if sha256_file(f) != man["forecast_sha256"]:
        sys.exit(f"{f} changed after it was saved (hash mismatch)")
    return runs[-1].parent, man, pd.read_csv(f)


def header(ws, cols, row=1):
    for j, (h, w) in enumerate(cols, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font = F(bold=True, color="FFFFFF")
        c.fill = HDR
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
        ws.column_dimensions[L(j)].width = w
    ws.row_dimensions[row].height = 45


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--origin", type=int, default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    run_dir, man, fc = pick_run(a.origin)
    origin = int(man["origin"])
    months = list(man["forecast_months"])
    nxt = months[0]

    sales = load_sales()
    hist = sales[sales.YM <= origin].copy()
    hist["y"] = hist.Net_Sales_Qty.clip(lower=0)
    last = hist.sort_values("YM").groupby("ItemCode")
    oy = (origin // 100) * 100 + origin % 100
    ly_month = int(nxt.replace("-", "")) - 100
    ctx = pd.DataFrame({
        "last_actual": last.y.last(),
        "avg3": last.y.apply(lambda v: v.tail(3).mean()),
        "avg6": last.y.apply(lambda v: v.tail(6).mean()),
        "same_month_ly": hist[hist.YM == ly_month].set_index("ItemCode").y,
    })
    status = sales.sort_values("YM").groupby("ItemCode").Statusnumber.last().map(STATUS) \
        if "Statusnumber" in sales else pd.Series(dtype=str)
    names = pd.read_excel(C.ROOT / "data" / "Master Data" / "Agency map.xlsx")
    names = names.set_index("Code")
    pipe_path = C.ROOT / "data" / "supply_pipeline_current.csv"
    pipe = pd.read_csv(pipe_path).set_index("ItemCode") if pipe_path.exists() else None

    m1 = fc[fc.Horizon == "M+1"].copy().set_index("ItemCode")
    if C.ACTIVE_ONLY:
        m1 = m1[m1.index.map(status) == "Active"]
        fc = fc[fc.ItemCode.isin(m1.index)]
    rel_order = {"Low": 0, "Medium": 1, "High": 2}
    m1 = m1.assign(_o=m1.Reliability.map(rel_order)).sort_values(["_o", "Forecast_Qty"], ascending=[True, False])

    wb = Workbook()
    ws = wb.active
    ws.title = "Read Me"
    ws.column_dimensions["A"].width = 115
    lines = [
        (f"Net Sales forecast - {nxt} (next month) and {months[0]} to {months[-1]}", F(bold=True, size=14)),
        (f"Forecast made from data up to {origin // 100}-{origin % 100:02d} (last closed month). "
         f"Run {run_dir.name}.", F(italic=True)),
        ("", F()),
        ("COLUMNS", F(bold=True)),
        ("- Sales forecast: expected Net Sales (invoices - returns). Use for sales plans / budgets.", F()),
        ("- Low / High (80% range): actual sales should fall inside this range about 4 times in 5.", F()),
        ("- Demand forecast: what customers would buy if stock were available. Use for ordering / stock-out prevention.", F()),
        ("- Demand - Sales: units expected to be lost to supply problems (large where the SKU is out of stock).", F()),
        ("- Reliability: High = trust it (~20% typical error), Medium (~27%), Low (~50-75%): check the reason first.", F()),
        ("- Context: last month, 3- and 6-month averages, same month last year, stock now and incoming (ToBeGRNs).", F()),
        ("", F()),
        ("NOTES", F(bold=True)),
        ("- Status is today's product status. Discontinued SKUs are still forecast; confirm phase-outs.", F()),
        ("- SKU 612103 has no sales history: shown as 0 (COLD_START).", F()),
        ("- Sorted Low reliability first, then by size: review the top of the sheet first.", F()),
    ]
    for i, (t, f_) in enumerate(lines, 1):
        c = ws.cell(row=i, column=1, value=t)
        c.font = f_
        c.alignment = Alignment(wrap_text=True)

    # ------------------------------------------------------------ next month ----
    wn = wb.create_sheet(f"Next month {nxt}")
    cols = [("ItemCode", 10), ("Product", 16), ("Agency", 14), ("Status (today)", 13), ("Reliability", 10),
            ("Reliability reasons", 38), ("ABC", 6), ("Demand pattern", 11),
            (f"Sales forecast {nxt}", 13), ("Low (80%)", 11), ("High (80%)", 11),
            (f"Demand forecast {nxt}", 13), ("Demand - Sales", 12),
            (f"Last actual {origin // 100}-{origin % 100:02d}", 12), ("Avg last 3 m", 11), ("Avg last 6 m", 11),
            (f"Same month last year", 12), ("Forecast vs avg 3m", 10),
            ("WH stock now", 12), ("Incoming (ToBeGRN)", 12), ("Next delivery", 12), ("Cover incl. incoming (months)", 11)]
    header(wn, cols)
    n = len(m1)
    for i, (sku, r) in enumerate(m1.iterrows(), 2):
        p = pipe.loc[sku] if pipe is not None and sku in pipe.index else None
        vals = [int(sku), names["Name"].get(sku, ""), names["AgencyName"].get(sku, ""), status.get(sku, ""),
                r.Reliability, r.Reliability_Reasons, r.get("ABC_Class", ""), r.get("Demand_Pattern", ""),
                float(r.Forecast_Qty), r.get("Lower_80"), r.get("Upper_80"), r.get("Demand_Qty"), None,
                ctx["last_actual"].get(sku), ctx["avg3"].get(sku), ctx["avg6"].get(sku), ctx["same_month_ly"].get(sku),
                None,
                None if p is None else p.get("Now_Available_Primary_Inventory_Qty"),
                None if p is None else p.get("ToBeGRN_Qty_EA"),
                None if p is None else (p.get("ToBeGRN_Next_Delivery") if isinstance(p.get("ToBeGRN_Next_Delivery"), str) else None),
                None if p is None else p.get("Cover_Months_Incl_ToBeGRN")]
        for j, v in enumerate(vals, 1):
            if isinstance(v, (float, np.floating)) and np.isnan(v):
                v = None
            elif isinstance(v, np.integer):
                v = int(v)
            elif isinstance(v, np.floating):
                v = float(v)
            c = wn.cell(row=i, column=j, value=v)
            c.font = F()
        wn.cell(row=i, column=13, value=f'=IF(L{i}="","",L{i}-I{i})')
        wn.cell(row=i, column=18, value=f'=IF(OR(O{i}="",O{i}=0),"",I{i}/O{i}-1)')
        for j in (9, 10, 11, 12, 13, 14, 15, 16, 17, 19, 20):
            wn.cell(row=i, column=j).number_format = "#,##0;(#,##0);-"
        wn.cell(row=i, column=18).number_format = "+0%;-0%;0%"
        wn.cell(row=i, column=22).number_format = "0.0"
        wn.cell(row=i, column=6).alignment = Alignment(wrap_text=False)
        wn.cell(row=i, column=5).fill = PatternFill("solid", start_color=REL_FILL.get(r.Reliability, "FFFFFF"))
    wn.freeze_panes = "C2"
    wn.auto_filter.ref = f"A1:{L(len(cols))}{n + 1}"

    # -------------------------------------------------------------- 6 months ----
    w6 = wb.create_sheet("6 months")
    cols6 = [("ItemCode", 10), ("Product", 16), ("Status (today)", 13), ("Reliability", 10)] + \
            [(f"Sales {m}", 11) for m in months] + [(f"Demand {m}", 11) for m in months] + \
            [("Sales 6m total", 13), ("Demand 6m total", 13)]
    header(w6, cols6)
    ps = fc.pivot_table(index="ItemCode", columns="Forecast_Month", values="Forecast_Qty")
    pdm = fc.pivot_table(index="ItemCode", columns="Forecast_Month", values="Demand_Qty") if "Demand_Qty" in fc else None
    for i, sku in enumerate(m1.index, 2):
        vals = [int(sku), names["Name"].get(sku, ""), status.get(sku, ""), m1.at[sku, "Reliability"]]
        vals += [float(ps.at[sku, m]) for m in months]
        vals += [float(pdm.at[sku, m]) if pdm is not None else None for m in months]
        for j, v in enumerate(vals, 1):
            w6.cell(row=i, column=j, value=v).font = F()
        k = len(months)
        s0, d0 = 5, 5 + k
        w6.cell(row=i, column=d0 + k, value=f"=SUM({L(s0)}{i}:{L(s0 + k - 1)}{i})").font = F(bold=True)
        w6.cell(row=i, column=d0 + k + 1, value=f"=SUM({L(d0)}{i}:{L(d0 + k - 1)}{i})").font = F(bold=True)
        for j in range(5, d0 + k + 2):
            w6.cell(row=i, column=j).number_format = "#,##0;(#,##0);-"
        w6.cell(row=i, column=4).fill = PatternFill("solid", start_color=REL_FILL.get(m1.at[sku, "Reliability"], "FFFFFF"))
    w6.freeze_panes = "C2"
    w6.auto_filter.ref = f"A1:{L(len(cols6))}{n + 1}"

    # --------------------------------------------------------------- summary ----
    ss = wb.create_sheet("Summary", 1)
    ss.column_dimensions["A"].width = 26
    for j in range(2, 8):
        ss.column_dimensions[L(j)].width = 15
    ss["A1"] = f"Summary - {nxt} forecast (formulas over the 'Next month' sheet)"
    ss["A1"].font = F(bold=True, size=13)
    src = f"'Next month {nxt}'!"
    R = lambda col: f"{src}${col}$2:${col}${n + 1}"
    hd = ["Group", "SKUs", "Sales forecast", "% of sales", "Demand forecast", "Demand - Sales"]
    for j, h in enumerate(hd, 1):
        c = ss.cell(row=3, column=j, value=h)
        c.font = F(bold=True, color="FFFFFF")
        c.fill = HDR
    groups = [("High", "E"), ("Medium", "E"), ("Low", "E"), ("Active", "D"), ("To be discontinued", "D"),
              ("Temp. discontinued", "D"), ("Discontinued/other", "D")]
    r0 = 4
    for k, (g, col) in enumerate(groups):
        i = r0 + k
        ss.cell(row=i, column=1, value=("Reliability: " if col == "E" else "Status: ") + g)
        ss.cell(row=i, column=2, value=f'=COUNTIF({R(col)},"{g}")')
        ss.cell(row=i, column=3, value=f'=SUMIF({R(col)},"{g}",{R("I")})')
        ss.cell(row=i, column=4, value=f"=C{i}/$C${r0 + len(groups)}")
        ss.cell(row=i, column=5, value=f'=SUMIF({R(col)},"{g}",{R("L")})')
        ss.cell(row=i, column=6, value=f"=E{i}-C{i}")
    t = r0 + len(groups)
    ss.cell(row=t, column=1, value="TOTAL (all SKUs)").font = F(bold=True)
    ss.cell(row=t, column=2, value=f"=COUNTA({R('A')})")
    ss.cell(row=t, column=3, value=f"=SUM({R('I')})")
    ss.cell(row=t, column=4, value=f"=C{t}/C{t}")
    ss.cell(row=t, column=5, value=f"=SUM({R('L')})")
    ss.cell(row=t, column=6, value=f"=E{t}-C{t}")
    for i in range(r0, t + 1):
        for j in range(1, 7):
            c = ss.cell(row=i, column=j)
            c.font = F(bold=(i == t))
            c.number_format = "0.0%" if j == 4 else "#,##0"
        if i < r0 + 3:
            ss.cell(row=i, column=1).fill = PatternFill("solid", start_color=list(REL_FILL.values())[i - r0])

    out = Path(a.out) if a.out else C.OUTPUT_ROOT / f"Forecast_{nxt}_all_SKUs.xlsx"
    wb.save(out)
    print(f"[excel] {n} SKUs -> {out}")


if __name__ == "__main__":
    main()
