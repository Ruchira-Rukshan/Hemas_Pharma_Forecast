"""Build the supply files from the raw SAP exports.

    python -m Forecast_Net.build_supply                 # reads data/raw_supply/*.csv

Inputs  (data/raw_supply/, replace/append every month, keep an archive copy):
    PrimaryGRN.csv                      goods receipts (actual arrivals)
    ConractandCostingPurchaseOrder.csv  all purchase-order lines
    ToBeGRNs.csv                        POs truly pending today (promised dates)
    OpenPurchaseOrders.csv              import contracts (55...)
    LeadTime.csv (optional)             planned lead time per product -> data/lead_time_master.csv

Outputs (data/):
    supply_monthly.csv          one row per SKU x closed month (same keys as sales.csv)
    supply_pipeline_current.csv one row per SKU: what is on the way TODAY
    lead_times_estimated.csv    per-SKU lead times measured from the data (estimates)

PO number prefix:  46 local | 49 foreign | 45 local FREE (bonus stock) | 47 foreign FREE (bonus stock)

Free-goods POs (45/47): ~42M units ordered but almost nothing appears in PrimaryGRN, so
`Open_PO_Qty_Free_EOM` is unreliable and is NOT part of `Open_PO_Qty_EOM`.
About 3/4 of recent local+foreign PO quantity is later closed without any receipt (cancelled),
so as-of open quantity overstates supply that will really arrive; ToBeGRNs is the reliable
current pipeline.

Rules (config below, agreed with the business):
    * PO line counts as incoming supply only while it is <= PO_STALE_DAYS old
      (or <= PO_STALE_DAYS since its last receipt, if partly received).
    * Contract line counts only while <= CONTRACT_STALE_DAYS old.

LEAKAGE: every `*_EOM`, `Receipt_*` and `Ordered_*` value for month m uses only
rows dated <= end of month m (tested). Columns starting with `Hindsight_` use the
month's own receipts and are meant for CLEANING training history, never as
forecast features.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C

PO_STALE_DAYS = 90
CONTRACT_STALE_DAYS = 365
STOCKOUT_COVER = 0.25          # months of cover below which a month counts as stock-out
MIN_AVG_SALES = 50             # ignore near-dead SKUs when flagging stock-outs
PO_TYPES = {"46": "Local", "49": "Foreign", "45": "FreeLocal", "47": "FreeForeign"}
RAW_DIR = Path(C.ROOT / "data" / "raw_supply")
OUT_DIR = Path(C.ROOT / "data")


def po_group(prefix: pd.Series) -> pd.Series:
    t = prefix.map(PO_TYPES).fillna("Other")
    return t.replace({"FreeLocal": "Free", "FreeForeign": "Free"})


# ----------------------------------------------------------------- loading ----
def load_raw(raw_dir: Path = RAW_DIR) -> dict:
    need = {"gr": "PrimaryGRN.csv", "cc": "ConractandCostingPurchaseOrder.csv",
            "tb": "ToBeGRNs.csv", "op": "OpenPurchaseOrders.csv"}
    miss = [f for f in need.values() if not (raw_dir / f).exists()]
    if miss:
        raise FileNotFoundError(f"missing in {raw_dir}: {miss}")
    gr = pd.read_csv(raw_dir / need["gr"], low_memory=False).dropna(subset=["ItemCode", "PurchaseOrderNumber"])
    gr = gr.assign(ItemCode=gr.ItemCode.astype(int), DocDate=pd.to_datetime(gr.DocDate),
                   PurchaseOrderNumber=gr.PurchaseOrderNumber.astype("int64"))
    cc = pd.read_csv(raw_dir / need["cc"], low_memory=False)
    cc["POCreateDate"] = pd.to_datetime(cc.POCreateDate)
    tb = pd.read_csv(raw_dir / need["tb"])
    tb["DeliveryDate"] = pd.to_datetime(tb.DeliveryDate)
    tb["DocDate"] = pd.to_datetime(tb.DocDate)
    op = pd.read_csv(raw_dir / need["op"])
    for c in ("DocDate", "ValidityStartDate", "ValidityEndDate", "DeliveryLineItemEndDate"):
        op[c] = pd.to_datetime(op[c])
    return dict(gr=gr, cc=cc, tb=tb, op=op)


def _validate(raw: dict):
    gr, cc = raw["gr"], raw["cc"]
    for name, d, cols in [("PrimaryGRN", gr, ["ItemCode", "DocDate", "Qty", "PurchaseOrderNumber"]),
                          ("PurchaseOrders", cc, ["ItemCode", "PONumber", "POQuantity", "POCreateDate"])]:
        bad = [c for c in cols if c not in d.columns]
        if bad:
            raise ValueError(f"{name}: missing columns {bad}")
    if gr.Qty.isna().any() or cc.POQuantity.isna().any():
        raise ValueError("null quantities in receipts / purchase orders")
    if gr.DocDate.max() < pd.Timestamp.today() - pd.Timedelta(days=45):
        print(f"[supply] WARNING: newest receipt is {gr.DocDate.max().date()} - extract looks stale")


# ----------------------------------------------------------------- monthly ----
def build_supply_monthly(sales: pd.DataFrame, gr: pd.DataFrame, cc: pd.DataFrame,
                         last_closed: int, po_stale_days: int = PO_STALE_DAYS) -> pd.DataFrame:
    s = sales[sales["Time_Index"] <= last_closed].copy()
    s = s.sort_values(["ItemCode", "Time_Index"]).reset_index(drop=True)
    s["ym"] = s["Year"] * 100 + s["MonthNo"]
    months = sorted(s["ym"].unique())
    month_end = {m: pd.Timestamp(year=m // 100, month=m % 100, day=1) + pd.offsets.MonthEnd(0) for m in months}

    gr = gr.copy()
    gr["ym"] = gr.DocDate.dt.year * 100 + gr.DocDate.dt.month
    gr["grp"] = po_group(gr.PurchaseOrderNumber.astype(str).str[:2])
    rec = gr.pivot_table(index=["ItemCode", "ym"], columns="grp", values="Qty", aggfunc="sum", fill_value=0)
    rec.columns = [f"Receipt_Qty_{c}" for c in rec.columns]
    rec["Receipt_Qty"] = rec.sum(axis=1)
    rec["Receipt_Batches"] = gr[gr.Qty > 0].groupby(["ItemCode", "ym"]).size()
    rec = rec.reset_index().rename(columns={"ym": "ym"})

    cc = cc.copy()
    cc["grp"] = po_group(cc.PONumber.astype(str).str[:2])
    cc["ym"] = cc.POCreateDate.dt.year * 100 + cc.POCreateDate.dt.month
    ordd = cc.groupby(["ItemCode", "ym"]).POQuantity.sum().rename("Ordered_Qty").reset_index()

    lines = cc.groupby(["PONumber", "ItemCode"]).agg(po=("POQuantity", "sum"), created=("POCreateDate", "min"),
                                                      grp=("grp", "first")).reset_index()
    key = ["PurchaseOrderNumber", "ItemCode"]
    opens = []
    for m in months:
        d = month_end[m]
        L = lines[lines.created <= d]
        g = gr[gr.DocDate <= d].groupby(key).agg(cum=("Qty", "sum"), last=("DocDate", "max")).reset_index()
        x = L.merge(g, left_on=["PONumber", "ItemCode"], right_on=key, how="left")
        x["cum"] = x["cum"].fillna(0)
        ref = x["last"].fillna(x["created"])
        live = (d - ref).dt.days <= po_stale_days
        x["open"] = np.where(live, (x.po - x.cum).clip(lower=0), 0.0)
        x = x[x.open > 0]
        p = x.pivot_table(index="ItemCode", columns="grp", values="open", aggfunc="sum", fill_value=0)
        p.columns = [f"Open_PO_Qty_{c}_EOM" for c in p.columns]
        # Free-goods POs (45/47) are almost never booked in PrimaryGRN, so their "open" quantity is
        # meaningless: kept as its own column, excluded from the total.
        p["Open_PO_Qty_EOM"] = p.drop(columns=[c for c in p.columns if "Free" in c]).sum(axis=1)
        p["ym"] = m
        opens.append(p.reset_index())
    opn = pd.concat(opens, ignore_index=True)

    out = s.merge(rec, on=["ItemCode", "ym"], how="left").merge(ordd, on=["ItemCode", "ym"], how="left") \
           .merge(opn, on=["ItemCode", "ym"], how="left")
    for col in out.columns:
        if col.startswith(("Receipt_", "Ordered_", "Open_PO_")):
            out[col] = out[col].fillna(0)
    for g in ("Local", "Foreign", "Free", "Other"):
        for pre in ("Receipt_Qty_", "Open_PO_Qty_"):
            name = pre + g + ("_EOM" if pre.startswith("Open") else "")
            if name not in out:
                out[name] = 0.0

    # --- stock-out flags -----------------------------------------------------
    y = out["Net_Sales_Qty"].clip(lower=0)
    avg12 = y.groupby(out["ItemCode"]).transform(lambda v: v.rolling(12, min_periods=3).mean().shift(1))
    base = avg12.clip(lower=1)
    avail = out["Available_Primary_Inventory_Qty"]
    insp = out.get("Inspection_Stock_Qty", 0)
    out["Avg_Sales_12m_Prior"] = avg12.round(2)
    out["Cover_Months_Opening"] = (avail / base).round(3)
    out["Hindsight_Cover_Months_Incl_Receipts"] = ((avail + insp + out["Receipt_Qty"]) / base).round(3)
    live_sku = avg12 > MIN_AVG_SALES
    out["StockOut_Opening_Flag"] = ((out["Cover_Months_Opening"] < STOCKOUT_COVER) & live_sku).astype(int)
    out["Hindsight_StockOut_Flag"] = ((out["Hindsight_Cover_Months_Incl_Receipts"] < STOCKOUT_COVER) & live_sku).astype(int)
    out["Cover_Months_Incl_OpenPO_EOM"] = ((out["Open_PO_Qty_EOM"] + out["Total_Primary_Inventory_Qty"]) / base).round(3)

    keep = ["ItemCode", "Time_Index", "Receipt_Qty", "Receipt_Qty_Local", "Receipt_Qty_Foreign", "Receipt_Qty_Free",
            "Receipt_Batches", "Ordered_Qty", "Open_PO_Qty_EOM", "Open_PO_Qty_Local_EOM", "Open_PO_Qty_Foreign_EOM",
            "Open_PO_Qty_Free_EOM", "Avg_Sales_12m_Prior", "Cover_Months_Opening", "Cover_Months_Incl_OpenPO_EOM",
            "StockOut_Opening_Flag", "Hindsight_Cover_Months_Incl_Receipts", "Hindsight_StockOut_Flag"]
    res = out[keep].copy()
    for c in res.columns:
        if c.startswith(("Receipt_", "Ordered_", "Open_PO_")):
            res[c] = res[c].round(2)
    return res


# ---------------------------------------------------------------- pipeline ----
def build_pipeline_current(sales: pd.DataFrame, raw: dict, last_closed: int,
                           contract_stale_days: int = CONTRACT_STALE_DAYS) -> pd.DataFrame:
    tb, op = raw["tb"], raw["op"]
    asof = pd.to_datetime(tb["CreationDate"]).max().normalize()
    snap_m = pd.Period(asof, "M")
    p = pd.DataFrame({"ItemCode": sorted(set(sales.ItemCode))})
    t = tb.copy()
    t["m_off"] = (t.DeliveryDate.dt.year - snap_m.year) * 12 + (t.DeliveryDate.dt.month - snap_m.month)
    ea = t[t.UnitOfMeasure == "EA"]
    p = p.merge(ea.groupby("ItemCode").OpenQty.sum().rename("ToBeGRN_Qty_EA"), on="ItemCode", how="left")
    for k in range(0, 6):
        lab = f"ToBeGRN_Qty_Due_M{k}"
        p = p.merge(ea[ea.m_off == k].groupby("ItemCode").OpenQty.sum().rename(lab), on="ItemCode", how="left")
    p = p.merge(ea[ea.m_off < 0].groupby("ItemCode").OpenQty.sum().rename("ToBeGRN_Qty_Overdue"), on="ItemCode", how="left")
    p = p.merge(ea[ea.m_off > 5].groupby("ItemCode").OpenQty.sum().rename("ToBeGRN_Qty_Due_Later"), on="ItemCode", how="left")
    p = p.merge(t[t.UnitOfMeasure != "EA"].groupby("ItemCode").OpenQty.sum().rename("ToBeGRN_Qty_NonEA_Unconverted"),
                on="ItemCode", how="left")
    p = p.merge(t.groupby("ItemCode").DeliveryDate.min().rename("ToBeGRN_Next_Delivery"), on="ItemCode", how="left")
    c = op[(op.PendingQty > 0) & ((asof - op.DocDate).dt.days <= contract_stale_days)]
    p = p.merge(c.groupby("ProductCode").agg(Contract_Open_Qty=("PendingQty", "sum"),
                                             Contract_Next_End_Date=("DeliveryLineItemEndDate", "min"),
                                             Contract_Lines=("DocNumber", "nunique")).rename_axis("ItemCode").reset_index(),
                on="ItemCode", how="left")
    cur = sales[sales.Time_Index == sales.Time_Index.max()].set_index("ItemCode")
    for col in ("Available_Primary_Inventory_Qty", "Inspection_Stock_Qty", "Distributor_Inventory_Qty"):
        p[f"Now_{col}"] = p.ItemCode.map(cur[col])
    y = sales[sales.Time_Index <= last_closed].assign(y=lambda d: d.Net_Sales_Qty.clip(lower=0))
    avg6 = y.sort_values("Time_Index").groupby("ItemCode").y.apply(lambda v: v.tail(6).mean())
    p["Avg_Sales_6m"] = p.ItemCode.map(avg6).round(2)
    p["Cover_Months_Now"] = (p["Now_Available_Primary_Inventory_Qty"] / p["Avg_Sales_6m"].clip(lower=1)).round(3)
    p["Cover_Months_Incl_ToBeGRN"] = ((p["Now_Available_Primary_Inventory_Qty"] + p["Now_Inspection_Stock_Qty"]
                                       + p["ToBeGRN_Qty_EA"].fillna(0)) / p["Avg_Sales_6m"].clip(lower=1)).round(3)
    p.insert(1, "Snapshot_Date", asof.date().isoformat())
    return p.fillna({c: 0 for c in p.columns if c.startswith(("ToBeGRN_Qty", "Contract_Open", "Contract_Lines"))})


# -------------------------------------------------------------- lead times ----
def lead_times(raw: dict) -> pd.DataFrame:
    gr, cc, op = raw["gr"], raw["cc"], raw["op"]
    first = gr.groupby(["PurchaseOrderNumber", "ItemCode"]).DocDate.min().rename("first_grn").reset_index()
    po = cc.groupby(["PONumber", "ItemCode"]).agg(created=("POCreateDate", "min"),
                                                  agr=("AgreementNo", "first")).reset_index()
    po = po.merge(first, left_on=["PONumber", "ItemCode"], right_on=["PurchaseOrderNumber", "ItemCode"])
    po["po_to_grn"] = (po.first_grn - po.created).dt.days
    po = po[po.po_to_grn.between(0, 365) & (po.created >= "2022-01-01")]
    a = po.dropna(subset=["agr"]).assign(agr=lambda d: d.agr.astype("int64"))
    a = a.merge(op[["DocNumber", "ProductCode", "DocDate"]], left_on=["agr", "ItemCode"],
                right_on=["DocNumber", "ProductCode"])
    a["contract_to_grn"] = (a.first_grn - a.DocDate).dt.days
    a = a[a.contract_to_grn >= 0]
    r = po.groupby("ItemCode").po_to_grn.agg(PO_to_GRN_Median_Days="median", PO_to_GRN_P90_Days=lambda v: v.quantile(.9),
                                             PO_to_GRN_N="size")
    k = a.groupby("ItemCode").contract_to_grn.agg(Contract_to_GRN_Median_Days="median",
                                                   Contract_to_GRN_P90_Days=lambda v: v.quantile(.9),
                                                   Contract_to_GRN_N="size")
    out = r.join(k, how="outer").reset_index()
    out["Note"] = ("ESTIMATE from linked contracts since Nov-2024; biased low (shipments still in transit are not "
                   "yet observed). Replace with the supply team's lead-time master if available.")
    return out.round(1)


# -------------------------------------------------------------- lead master ----
def lead_time_master(raw_dir: Path) -> pd.DataFrame | None:
    """data/raw_supply/LeadTime.csv (code, PlanningPeriodInMonths) -> ItemCode, Lead_Time_Months.
    0 = local supply arriving within the month; consumers treat it as 1 month (the running month)."""
    f = raw_dir / "LeadTime.csv"
    if not f.exists():
        return None
    d = pd.read_csv(f, encoding="utf-8-sig")
    d.columns = [c.strip() for c in d.columns]
    need = {"code", "PlanningPeriodInMonths"}
    if not need <= set(d.columns):
        raise ValueError(f"LeadTime.csv needs columns {need}, has {list(d.columns)}")
    d["ItemCode"] = pd.to_numeric(d["code"], errors="coerce")
    d["Lead_Time_Months"] = pd.to_numeric(d["PlanningPeriodInMonths"], errors="coerce")
    d = d.dropna(subset=["ItemCode", "Lead_Time_Months"]).astype({"ItemCode": int})
    if (d.Lead_Time_Months < 0).any():
        raise ValueError("negative lead times in LeadTime.csv")
    conflict = d.groupby("ItemCode").Lead_Time_Months.nunique().gt(1)
    if conflict.any():
        raise ValueError(f"conflicting lead times for {conflict[conflict].index[:10].tolist()}")
    return d.drop_duplicates("ItemCode")[["ItemCode", "Lead_Time_Months"]]


# -------------------------------------------------------------------- main ----
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", default=str(RAW_DIR))
    ap.add_argument("--out", default=str(OUT_DIR))
    a = ap.parse_args(argv)
    from .data_prep import detect_last_closed, load_focus, load_sales
    sales_all = load_sales()
    last_closed, notes = detect_last_closed(sales_all, load_focus(), strict=False)
    raw = load_raw(Path(a.raw))
    _validate(raw)
    out = Path(a.out)
    sm = build_supply_monthly(sales_all, raw["gr"], raw["cc"], last_closed)
    sm.to_csv(out / "supply_monthly.csv", index=False)
    pc = build_pipeline_current(sales_all, raw, last_closed)
    pc.to_csv(out / "supply_pipeline_current.csv", index=False)
    lt = lead_times(raw)
    lt.to_csv(out / "lead_times_estimated.csv", index=False)
    ltm = lead_time_master(Path(a.raw))
    if ltm is not None:
        ltm.to_csv(out / "lead_time_master.csv", index=False)
    meta = {"last_closed_month": last_closed, "supply_monthly_rows": len(sm), "pipeline_skus": len(pc),
            "lead_time_skus": len(lt), "lead_time_master_skus": None if ltm is None else len(ltm), "po_stale_days": PO_STALE_DAYS, "contract_stale_days": CONTRACT_STALE_DAYS,
            "po_types": PO_TYPES, "newest_receipt": str(raw["gr"].DocDate.max().date()),
            "snapshot_date": str(pc.Snapshot_Date.iloc[0])}
    (out / "supply_monthly.csv.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
