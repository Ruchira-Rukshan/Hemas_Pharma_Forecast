"""Supply exception list: which SKUs will run short, when, by how much, and what to do.

    python -m Forecast_Net.exceptions                  # latest production run
    python -m Forecast_Net.exceptions --origin 202610

Monthly projection per SKU (forecast months M+1..M+6):
    available(m) = stock at start of m + arrivals in m
    sold(m)      = min(available, demand forecast)
    lost(m)      = demand forecast - sold            (demand that cannot be served)
    stock end(m) = available - sold

Stock is treated as ONE pool: company warehouse (available + QC) + distributor stock,
because Net Sales are distributor sales and distributors keep selling from their own
stock (checked: distributor stock balances to within 0.5 %, ~1.6 months of sales).

Shortages are split by lead time L (months):
    shortage before L  -> cannot be fixed by a new order: EXPEDITE / URGENT
    shortage from L on -> fixable: ORDER THIS MONTH / PLAN (latest order month = shortage month - L)
Lead time: data/lead_time_master.csv (ItemCode, Lead_Time_Months; on Databricks vwitem.PlanningPeriodInMonths,
the SAP planning period) if present, else the contract->receipt
estimate, else DEFAULT_LEAD_MONTHS. Estimates are biased low; a supply-team master is better.
SKUs with an open contract use ~1 month: a call-off arrives fast (PO->receipt median 7 days).

Inputs, all known TODAY (no sales of the open/held-out month are read):
    * start stock   = warehouse available + QC + distributor stock at the start of the first
                      forecast month (sales.csv opening stock of that month = previous month-end)
    * arrivals      = receipts already booked in the first forecast month (PrimaryGRN)
                      + confirmed pending deliveries (ToBeGRNs) in their due month;
                        overdue / due-this-month lines are assumed to arrive next month
    * demand        = Demand_Qty from the locked production run (falls back to Forecast_Qty)
Open contracts are shown for information only (no reliable timing).

This is an operational projection, not a validated model: it cannot be backtested
because ToBeGRNs exists only for today. From January 2027 the monthly job keeps a copy in
pharma_test.frctest.forecast_tobegrn_snapshots, so later projections can be checked.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from .data_prep import load_sales, sha256_file
from .feed import read_table

RISK_COVER = 0.5          # end stock below half a month of next month's demand -> at risk
DEFAULT_LEAD_MONTHS = 3   # used when no lead time is known for a SKU
MIN_LEAD_MONTHS = 1
STATUS = {1: "Active", 2: "To be discontinued", 3: "Temp. discontinued", 4: "Discontinued/other"}


def latest_run(origin=None):
    runs = sorted((C.OUTPUT_ROOT / "production").glob(f"production_{origin or '*'}_*/manifest.json"))
    runs = [r for r in runs if json.loads(r.read_text()).get("status") == "COMMITTED"]
    if not runs:
        sys.exit("no committed production run")
    man = json.loads(runs[-1].read_text())
    f = runs[-1].parent / man["forecast_file"]
    if sha256_file(f) != man["forecast_sha256"]:
        sys.exit("forecast file changed after commit")
    return runs[-1].parent, man, pd.read_csv(f)


def project(fc: pd.DataFrame, sales: pd.DataFrame, raw_dir: Path, months: list[str]) -> pd.DataFrame:
    col = "Demand_Qty" if "Demand_Qty" in fc else "Forecast_Qty"
    dem = fc.pivot_table(index="ItemCode", columns="Forecast_Month", values=col)[months].clip(lower=0)
    sal = fc.pivot_table(index="ItemCode", columns="Forecast_Month", values="Forecast_Qty")[months]

    from .live_stock import arrivals, opening_stock
    st = opening_stock(sales, months[0], dem.index)
    wh, dist, start = st["Start_WH"], st["Start_Distributor"], st["Start_Stock"]
    arr, next_del, snap = arrivals(months, dem.index, raw_dir)

    rows = []
    for sku in dem.index:
        stock = start[sku]
        lost, end, first_risk, first_out = [], [], None, None
        for i, m in enumerate(months):
            avail = stock + arr.at[sku, i]
            d = dem.at[sku, m]
            sold = min(avail, d)
            lost.append(d - sold)
            stock = avail - sold
            end.append(stock)
            nxt = dem.at[sku, months[i + 1]] if i + 1 < len(months) else d
            if first_out is None and d - sold > 0.01 * max(d, 1):
                first_out = m
            if first_risk is None and stock < RISK_COVER * max(nxt, 1):
                first_risk = m
        rows.append(dict(ItemCode=sku, Start_Stock=round(start[sku]), Start_WH=round(wh[sku]), Start_Distributor=round(dist[sku]),
                         Lost_List=lost, Booked_Receipts_M1=round(arr.at[sku, 0]),
                         Incoming_Confirmed=round(arr.loc[sku, 1:].sum()),
                         Next_Delivery=next_del.loc[sku],
                         First_Shortage_Month=first_out, First_Risk_Month=first_risk,
                         **{f"Demand {m}": round(dem.at[sku, m]) for m in months},
                         **{f"End stock {m}": round(end[i]) for i, m in enumerate(months)},
                         **{f"Lost {m}": round(lost[i]) for i, m in enumerate(months)},
                         Lost_3m=round(sum(lost[:3])), Lost_6m=round(sum(lost)),
                         Sales_Fc_M1=round(sal.at[sku, months[0]])))
    out = pd.DataFrame(rows)
    out.attrs["snapshot"] = str(snap.date())
    return out


def action(r, months):
    """Returns (action text, priority, unavoidable lost units)."""
    # an open contract can be called off fast (PO->receipt median 7 days, p90 21) -> ~1 month
    if getattr(r, "Segment", "") == "Dormant":
        stock = (r.Start_WH or 0) + (r.Start_Distributor or 0)
        return (f"REVIEW: dormant (no sales in 12 months) - check status"
                + (f"; {stock:,.0f} units still in stock (expiry risk)" if stock > 0 else "")), 5, 0.0
    L = 1 if r.Contract_Open_Qty > 0 else int(r.Lead_Time_Months)
    lost = r.Lost_List
    unavoidable = sum(lost[:L])
    if r.Status != "Active":
        return "Confirm phase-out / do not reorder", 5, unavoidable
    if r.First_Shortage_Month is not None and isinstance(r.First_Shortage_Month, str):
        s = months.index(r.First_Shortage_Month)
        if s < L:
            if r.Incoming_Confirmed > 0:
                return (f"EXPEDITE: short from {r.First_Shortage_Month}, next confirmed delivery "
                        f"{r.Next_Delivery_str} is too late (lead time ~{L} m)"), 1, unavoidable
            if r.Contract_Open_Qty > 0:
                return (f"URGENT: short from {r.First_Shortage_Month} - call off open contract now "
                        f"({int(r.Contract_Open_Qty):,} open; call-off arrives in ~1-3 weeks)"), 1, unavoidable
            return (f"URGENT: short from {r.First_Shortage_Month}, nothing on order - raise PO now "
                    f"(lead time ~{L} m, some loss likely)"), 1, unavoidable
        order_by = months[s - L]
        how = "call off open contract" if r.Contract_Open_Qty > 0 else "order"
        if s - L == 0:
            return f"ORDER THIS MONTH ({how}): short from {r.First_Shortage_Month} (lead time ~{L} m)", 2, unavoidable
        return f"PLAN: {how} by {order_by} - short from {r.First_Shortage_Month} (lead time ~{L} m)", 3, unavoidable
    if r.First_Risk_Month is not None and isinstance(r.First_Risk_Month, str):
        return f"WATCH: stock gets thin in {r.First_Risk_Month} (< 2 weeks)", 4, unavoidable
    return "OK", 6, unavoidable


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--origin", type=int, default=None)
    ap.add_argument("--raw", default=str(C.RAW_SUPPLY_DIR))
    a = ap.parse_args(argv)
    run_dir, man, fc = latest_run(a.origin)
    months = list(man["forecast_months"])
    sales = load_sales()
    out = project(fc, sales, Path(a.raw), months)

    m1 = fc[fc.Horizon == "M+1"].set_index("ItemCode")
    st = sales.sort_values("YM").groupby("ItemCode").Statusnumber.last().map(STATUS)
    pipe = pd.read_csv(C.DATA_DIR / "supply_pipeline_current.csv").set_index("ItemCode")
    lt = pd.read_csv(C.DATA_DIR / "lead_times_estimated.csv").set_index("ItemCode")
    names = read_table(C.AGENCY_MAP_PATH).set_index("Code")
    out["Product"] = out.ItemCode.map(names["Name"])
    out["Status"] = out.ItemCode.map(st).fillna("Unknown")
    if C.ACTIVE_ONLY:
        out = out[out.Status == "Active"].copy()
    out["ABC"] = out.ItemCode.map(m1["ABC_Class"]) if "ABC_Class" in m1 else ""
    out["Reliability"] = out.ItemCode.map(m1["Reliability"]) if "Reliability" in m1 else ""
    out["Segment"] = out.ItemCode.map(m1["Product_Segment"]) if "Product_Segment" in m1 else ""
    out["Contract_Open_Qty"] = out.ItemCode.map(pipe["Contract_Open_Qty"]).fillna(0)
    master = C.DATA_DIR / "lead_time_master.csv"
    lt_months = (lt["Contract_to_GRN_Median_Days"] / 30.4).round(1)
    out["Lead_Time_Source"] = np.where(out.ItemCode.map(lt_months).notna(), "estimate (contract->receipt)", "default")
    lead = out.ItemCode.map(lt_months)
    if master.exists():
        mm = pd.read_csv(master).set_index("ItemCode")["Lead_Time_Months"]
        has = out.ItemCode.isin(mm.index)
        lead = lead.where(~has, out.ItemCode.map(mm))
        out.loc[has, "Lead_Time_Source"] = "master"
    out["Lead_Time_Months"] = np.ceil(lead.fillna(DEFAULT_LEAD_MONTHS)).clip(lower=MIN_LEAD_MONTHS).astype(int)
    out["Next_Delivery_str"] = pd.to_datetime(out.Next_Delivery).dt.strftime("%Y-%m-%d").fillna("-")
    acts = [action(r, months) for r in out.itertuples()]
    out["Action"] = [x[0] for x in acts]
    out["Priority"] = [x[1] for x in acts]
    out["Lost_Unavoidable"] = [round(x[2]) for x in acts]
    out = out.drop(columns=["Lost_List"]).sort_values(["Priority", "Lost_Unavoidable", "Lost_6m"], ascending=[True, False, False])

    dest = C.OUTPUT_ROOT / "exceptions"
    dest.mkdir(parents=True, exist_ok=True)
    stem = f"supply_exceptions_{man['origin']}_{out.attrs.get('snapshot', '')}".replace("-", "")
    out.drop(columns=["Next_Delivery_str"]).to_csv(dest / f"{stem}.csv", index=False)
    meta = {"source_run": run_dir.name, "forecast_sha256": man["forecast_sha256"],
            "tobegrn_snapshot": out.attrs.get("snapshot"), "months": months,
            "demand_column": "Demand_Qty" if "Demand_Qty" in fc else "Forecast_Qty",
            "counts": out.Priority.value_counts().sort_index().to_dict()}
    (dest / f"{stem}.json").write_text(json.dumps(meta, indent=2, default=str))
    print(json.dumps(meta, indent=2, default=str))
    write_excel(out, months, meta, dest / f"{stem}.xlsx")
    print(f"[exceptions] -> {dest / (stem + '.csv')} and .xlsx")
    return out, months, meta, dest / stem



# ------------------------------------------------------------------ excel ----
def write_excel(out: pd.DataFrame, months: list[str], meta: dict, path: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    F = lambda **k: Font(name="Arial", **{"size": 10, **k})
    HDR = PatternFill("solid", start_color="1F4E78")
    PFILL = {1: "F8CBAD", 2: "FCE4D6", 3: "FFF2CC", 4: "DDEBF7", 5: "EDEDED", 6: "E2EFDA"}
    PNAME = {1: "1 Urgent / expedite", 2: "2 Order this month", 3: "3 Plan ahead", 4: "4 Watch",
             5: "5 Review (dormant / phase-out)", 6: "6 OK"}
    wb = Workbook()
    ws = wb.active
    ws.title = "Read Me"
    ws.column_dimensions["A"].width = 120
    txt = [("Supply exception list", F(bold=True, size=14)),
           (f"Forecast run {meta['source_run']} | confirmed deliveries (ToBeGRNs) as of {meta['tobegrn_snapshot']} | "
            f"demand = {meta['demand_column']}", F(italic=True)),
           ("", F()),
           ("HOW IT WORKS", F(bold=True)),
           ("Stock now (warehouse + QC + distributors) + receipts already booked this month + confirmed deliveries "
            "- demand forecast, month by month. Lost = demand that cannot be served.", F()),
           ("Shortages inside the lead time cannot be fixed by a new order (URGENT / EXPEDITE). Shortages after it can "
            "(ORDER THIS MONTH / PLAN). Open contract = call-off arrives in ~1-3 weeks.", F()),
           ("", F()),
           ("LIMITS - read before acting", F(bold=True, color="9C5700")),
           ("- Assumes NO new orders beyond confirmed deliveries. 'Lost 6m' is the cost of doing nothing, not a prediction.", F()),
           ("- Lead times are estimates from contract->receipt history (biased low) or a 3-month default. "
            "Put a supply-team master in data/lead_time_master.csv to replace them.", F()),
           ("- Not backtested: confirmed deliveries exist only for today. Treat as a decision aid; check each urgent line.", F()),
           ("- Demand for discontinued SKUs is not meaningful: they are listed as phase-out only.", F())]
    for i, (t, f_) in enumerate(txt, 1):
        c = ws.cell(row=i, column=1, value=t)
        c.font = f_
        c.alignment = Alignment(wrap_text=True)

    wa = wb.create_sheet("Actions")
    cols = [("Priority", 18), ("ItemCode", 10), ("Product", 16), ("ABC", 6), ("Reliability", 10), ("Action", 70),
            ("First shortage", 11), ("Lead time (m)", 9), ("Lead time source", 16),
            ("Stock now: warehouse", 12), ("Stock now: distributors", 12), ("Booked receipts this month", 12),
            ("Confirmed incoming", 12), ("Next delivery", 12), ("Open contract", 12),
            ("Unavoidable lost units", 13), ("Lost 6m if nothing ordered", 13), (f"Demand {months[0]}", 12)]
    for j, (h, w) in enumerate(cols, 1):
        c = wa.cell(row=1, column=j, value=h)
        c.font = F(bold=True, color="FFFFFF")
        c.fill = HDR
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
        wa.column_dimensions[L(j)].width = w
    wa.row_dimensions[1].height = 45
    for i, r in enumerate(out.itertuples(), 2):
        nd = pd.to_datetime(r.Next_Delivery).strftime("%Y-%m-%d") if pd.notna(r.Next_Delivery) else None
        vals = [PNAME[r.Priority], int(r.ItemCode), r.Product, r.ABC, r.Reliability, r.Action,
                r.First_Shortage_Month if isinstance(r.First_Shortage_Month, str) else None,
                int(r.Lead_Time_Months), r.Lead_Time_Source, r.Start_WH, r.Start_Distributor, r.Booked_Receipts_M1,
                r.Incoming_Confirmed, nd, r.Contract_Open_Qty, r.Lost_Unavoidable, r.Lost_6m,
                float(out.loc[r.Index, f"Demand {months[0]}"])]
        for j, v in enumerate(vals, 1):
            if isinstance(v, (np.integer,)):
                v = int(v)
            elif isinstance(v, (np.floating,)):
                v = float(v)
            c = wa.cell(row=i, column=j, value=v)
            c.font = F()
            if j >= 10 and j != 14:
                c.number_format = "#,##0;(#,##0);-"
        wa.cell(row=i, column=1).fill = PatternFill("solid", start_color=PFILL[r.Priority])
    n = len(out)
    wa.freeze_panes = "C2"
    wa.auto_filter.ref = f"A1:{L(len(cols))}{n + 1}"

    wp = wb.create_sheet("Projection")
    pc = [("ItemCode", 10), ("Priority", 18)] + [(f"Demand {m}", 11) for m in months] + \
         [(f"End stock {m}", 11) for m in months] + [(f"Lost {m}", 10) for m in months]
    for j, (h, w) in enumerate(pc, 1):
        c = wp.cell(row=1, column=j, value=h)
        c.font = F(bold=True, color="FFFFFF")
        c.fill = HDR
        c.alignment = Alignment(wrap_text=True, horizontal="center")
        wp.column_dimensions[L(j)].width = w
    for i, (_, r) in enumerate(out.iterrows(), 2):
        vals = [int(r.ItemCode), PNAME[r.Priority]] + [float(r[f"Demand {m}"]) for m in months] + \
               [float(r[f"End stock {m}"]) for m in months] + [float(r[f"Lost {m}"]) for m in months]
        for j, v in enumerate(vals, 1):
            c = wp.cell(row=i, column=j, value=v)
            c.font = F()
            if j > 2:
                c.number_format = "#,##0;(#,##0);-"
    wp.freeze_panes = "C2"

    ss = wb.create_sheet("Summary", 1)
    ss.column_dimensions["A"].width = 24
    for j in range(2, 6):
        ss.column_dimensions[L(j)].width = 16
    ss["A1"] = "Summary (formulas over the Actions sheet)"
    ss["A1"].font = F(bold=True, size=13)
    for j, h in enumerate(["Priority", "SKUs", "of which A class", "Unavoidable lost units",
                           "Lost 6m if nothing ordered"], 1):
        c = ss.cell(row=3, column=j, value=h)
        c.font = F(bold=True, color="FFFFFF")
        c.fill = HDR
    R = lambda col: f"Actions!${col}$2:${col}${n + 1}"
    for k, (p, name) in enumerate(PNAME.items(), 4):
        ss.cell(row=k, column=1, value=name).fill = PatternFill("solid", start_color=PFILL[p])
        ss.cell(row=k, column=2, value=f'=COUNTIF({R("A")},A{k})')
        ss.cell(row=k, column=3, value=f'=COUNTIFS({R("A")},A{k},{R("D")},"A")')
        ss.cell(row=k, column=4, value=f'=SUMIF({R("A")},A{k},{R("P")})')
        ss.cell(row=k, column=5, value=f'=SUMIF({R("A")},A{k},{R("Q")})')
    t = 4 + len(PNAME)
    ss.cell(row=t, column=1, value="Total").font = F(bold=True)
    for j, col in ((2, "B"), (3, "C"), (4, "D"), (5, "E")):
        ss.cell(row=t, column=j, value=f"=SUM({col}4:{col}{t - 1})").font = F(bold=True)
    for i in range(4, t + 1):
        for j in range(2, 6):
            ss.cell(row=i, column=j).number_format = "#,##0"
    from .io_utils import save_workbook
    save_workbook(wb, path)


if __name__ == "__main__":
    main()
