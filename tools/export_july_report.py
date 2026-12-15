"""Excel report of the honest July-2026 forecast (M+1..M+6) for all SKUs.

    python tools/export_july_report.py                 # focus + non-focus (experimental)
    python tools/export_july_report.py --focus-only

Focus SKUs: taken unchanged from the latest locked `final` run (trained on data <= 2026-07).
Non-focus SKUs: one extra model trained on focus + non-focus history <= 2026-07 with the same
frozen settings; leakage-free but NOT validated like the focus model -> marked experimental.
Actuals: closed months only (Aug, Sep, Oct 2026 at the time of writing).
"""
import argparse
import json
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Forecast_Net import config as C                                       # noqa: E402
from Forecast_Net.data_prep import detect_last_closed, load_focus, load_sales, prepare_history, sha256_file  # noqa: E402
from Forecast_Net.model import build_features, forecast_origin             # noqa: E402
from Forecast_Net.run_forecast import _load_selected                       # noqa: E402

ORIGIN = C.FINAL_CHECK_CUTOFF
FONT = "Arial"
HDR_FILL = PatternFill("solid", start_color="1F4E78")
SUB_FILL = PatternFill("solid", start_color="DDEBF7")
WARN_FILL = PatternFill("solid", start_color="FFF2CC")
NA_FILL = PatternFill("solid", start_color="F2F2F2")
THIN = Side(style="thin", color="BFBFBF")


def f(bold=False, color="000000", size=10, italic=False):
    return Font(name=FONT, bold=bold, color=color, size=size, italic=italic)


def latest_final():
    runs = sorted((C.OUTPUT_ROOT / "final").glob("final_*/manifest.json"))
    if not runs:
        sys.exit("No final run found. Run: python -m Forecast_Net.run_forecast final")
    man = json.loads(runs[-1].read_text())
    path = runs[-1].parent / man["forecast_file"]
    if sha256_file(path) != man["forecast_sha256"]:
        sys.exit(f"{path} changed after it was saved (hash mismatch)")
    return runs[-1].parent, man, pd.read_csv(path)


def nonfocus_forecast(run_dir: Path, focus: list) -> pd.DataFrame:
    cache = run_dir / "nonfocus_joint_202607.csv"
    if cache.exists():
        return pd.read_csv(cache)
    sel = _load_selected()
    raw = load_sales()
    present = set(raw.loc[raw.YM <= ORIGIN, "ItemCode"]) | set(focus)
    with tempfile.TemporaryDirectory() as tmp:
        fp = Path(tmp) / "all_skus.xlsx"
        pd.DataFrame({"Code": sorted(present)}).to_excel(fp, index=False)
        h, _, _ = prepare_history(ORIGIN, focus_path=fp)
    print(f"[report] training non-focus model on {h.ItemCode.nunique()} SKUs, data <= {ORIGIN} ...")
    fc = forecast_origin(build_features(h), ORIGIN, sel["config"], C.HORIZONS, sel["blend"])
    fc = fc[~fc.ItemCode.isin(focus)].reset_index(drop=True)
    fc.to_csv(cache, index=False)
    return fc


def actual_table(last_closed: int) -> pd.DataFrame:
    raw = load_sales()
    a = raw[(raw.YM > ORIGIN) & (raw.YM <= last_closed)][["ItemCode", "YM", C.TARGET_COL]]
    return a.assign(Actual=a[C.TARGET_COL].clip(lower=0)).drop(columns=C.TARGET_COL)


def header(ws, row, labels, widths=None):
    for j, lab in enumerate(labels, 1):
        c = ws.cell(row=row, column=j, value=lab)
        c.font = f(bold=True, color="FFFFFF")
        c.fill = HDR_FILL
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        c.border = Border(bottom=THIN)
        if widths:
            ws.column_dimensions[get_column_letter(j)].width = widths[j - 1]
    ws.row_dimensions[row].height = 32


def write_detail(ws, df: pd.DataFrame, banner: str | None):
    """Long sheet: one row per SKU x horizon. Error columns are formulas."""
    r0 = 1
    if banner:
        ws.cell(row=1, column=1, value=banner).font = f(bold=True, color="9C5700")
        ws.cell(row=1, column=1).fill = WARN_FILL
        r0 = 2
    cols = ["ItemCode", "Product", "Agency", "Status (today)", "Horizon", "Forecast Month",
            "Forecast (final)", "AI only", "MA3 at origin", "MA6 at origin", "Actual Net Sales",
            "Actual available (1/0)", "Abs Error Forecast", "Abs Error MA3", "Abs Error MA6", "Model", "History months"]
    header(ws, r0, cols, [11, 18, 15, 13, 9, 11, 13, 12, 12, 12, 13, 11, 13, 12, 12, 16, 10])
    for i, r in enumerate(df.itertuples(index=False), r0 + 1):
        vals = [r.ItemCode, r.Product, r.Agency, r.Status, r.Horizon, r.Forecast_Month,
                r.Forecast_Qty, r.AI_Forecast_Qty, r.Origin_MA3_Qty, r.Origin_MA6_Qty,
                r.Actual, r.Avail]
        for j, v in enumerate(vals, 1):
            if isinstance(v, float) and np.isnan(v):
                v = None
            ws.cell(row=i, column=j, value=v)
        ws.cell(row=i, column=13, value=f'=IF(L{i}=1,ABS(G{i}-K{i}),"")')
        ws.cell(row=i, column=14, value=f'=IF(L{i}=1,ABS(I{i}-K{i}),"")')
        ws.cell(row=i, column=15, value=f'=IF(L{i}=1,ABS(J{i}-K{i}),"")')
        ws.cell(row=i, column=16, value=r.Used_Model)
        ws.cell(row=i, column=17, value=r.History_Months)
    last = r0 + len(df)
    for row in ws.iter_rows(min_row=r0 + 1, max_row=last):
        for c in row:
            c.font = f()
        for j in (7, 8, 9, 10, 11, 13, 14, 15):
            row[j - 1].number_format = "#,##0.0;(#,##0.0);-"
        if row[11].value == 0:
            row[10].fill = NA_FILL
    ws.freeze_panes = ws.cell(row=r0 + 1, column=3)
    ws.auto_filter.ref = f"A{r0}:Q{last}"
    return r0 + 1, last


def write_wide(ws, df: pd.DataFrame, months: list, scored: list, banner: str | None):
    """One row per SKU: forecasts M+1..M+6, actuals and abs-error % for closed months."""
    r0 = 1
    if banner:
        ws.cell(row=1, column=1, value=banner).font = f(bold=True, color="9C5700")
        ws.cell(row=1, column=1).fill = WARN_FILL
        r0 = 2
    base = ["ItemCode", "Product", "Agency", "Status (today)", "Model", "History months", "MA3 at origin"]
    fc_h = [f"Forecast M+{k}\n{m}" for k, m in enumerate(months, 1)]
    ac_h = [f"Actual\n{m}" for m in scored]
    er_h = [f"Abs error %\n{m}" for m in scored]
    header(ws, r0, base + fc_h + ac_h + er_h,
           [11, 18, 15, 13, 16, 10, 12] + [13] * len(fc_h) + [12] * len(ac_h) + [11] * len(er_h))
    piv = df.pivot_table(index="ItemCode", columns="Forecast_Month", values="Forecast_Qty", aggfunc="first")
    act = df.pivot_table(index="ItemCode", columns="Forecast_Month", values="Actual", aggfunc="first")
    meta = df.drop_duplicates("ItemCode").set_index("ItemCode")
    nb, nf, na = len(base), len(months), len(scored)
    for i, sku in enumerate(meta.index, r0 + 1):
        m = meta.loc[sku]
        vals = [sku, m.Product, m.Agency, m.Status, m.Used_Model, m.History_Months, m.Origin_MA3_Qty]
        vals += [piv.at[sku, mo] if mo in piv.columns else None for mo in months]
        vals += [act.at[sku, mo] if (mo in act.columns and sku in act.index) else None for mo in scored]
        for j, v in enumerate(vals, 1):
            if isinstance(v, float) and np.isnan(v):
                v = None
            ws.cell(row=i, column=j, value=v).font = f()
        for k in range(na):
            fcol = get_column_letter(nb + 1 + k)                 # forecast for same month
            acol = get_column_letter(nb + nf + 1 + k)
            ecol = nb + nf + na + 1 + k
            ws.cell(row=i, column=ecol,
                    value=f'=IF(OR({acol}{i}="",{acol}{i}=0),"",ABS({fcol}{i}-{acol}{i})/{acol}{i})').font = f()
        for j in range(7, nb + nf + na + 1):
            ws.cell(row=i, column=j).number_format = "#,##0.0;(#,##0.0);-"
        for j in range(nb + nf + na + 1, nb + nf + 2 * na + 1):
            ws.cell(row=i, column=j).number_format = "0.0%"
    ws.freeze_panes = ws.cell(row=r0 + 1, column=3)
    ws.auto_filter.ref = f"A{r0}:{get_column_letter(nb + nf + 2 * na)}{r0 + len(meta)}"


def summary_block(ws, start_row, title, sheet, first, last, months, scored, note=None):
    ws.cell(row=start_row, column=1, value=title).font = f(bold=True, size=12)
    if note:
        ws.cell(row=start_row + 1, column=1, value=note).font = f(italic=True, color="9C5700")
    hr = start_row + 2
    labels = ["Horizon", "Forecast month", "Actuals?", "SKU-months scored", "Actual Net Sales",
              "Forecast", "MA3", "MA6", "WAPE Forecast", "WAPE MA3", "WAPE MA6", "Bias Forecast",
              "Improvement vs MA3 (pts)"]
    for j, lab in enumerate(labels, 1):
        c = ws.cell(row=hr, column=j, value=lab)
        c.font = f(bold=True)
        c.fill = SUB_FILL
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    ws.row_dimensions[hr].height = 30
    q = f"'{sheet}'!"
    rng = lambda col: f"{q}${col}${first}:${col}${last}"
    for k, mo in enumerate(months, 1):
        r = hr + k
        hz = f"M+{k}"
        ws.cell(row=r, column=1, value=hz)
        ws.cell(row=r, column=2, value=mo)
        ws.cell(row=r, column=3, value="Yes" if mo in scored else "Not yet")
        crit = f'{rng("E")},$A{r},{rng("L")},1'
        ws.cell(row=r, column=4, value=f"=COUNTIFS({crit})")
        ws.cell(row=r, column=5, value=f'=SUMIFS({rng("K")},{crit})')
        ws.cell(row=r, column=6, value=f'=SUMIFS({rng("G")},{crit})')
        ws.cell(row=r, column=7, value=f'=SUMIFS({rng("I")},{crit})')
        ws.cell(row=r, column=8, value=f'=SUMIFS({rng("J")},{crit})')
        for col, src in ((9, "M"), (10, "N"), (11, "O")):
            ws.cell(row=r, column=col, value=f'=IF($E{r}>0,SUMIFS({rng(src)},{crit})/$E{r},"")')
        ws.cell(row=r, column=12, value=f'=IF($E{r}>0,($F{r}-$E{r})/$E{r},"")')
        ws.cell(row=r, column=13, value=f'=IF($E{r}>0,($J{r}-$I{r})*100,"")')
        for j in range(1, 14):
            c = ws.cell(row=r, column=j)
            c.font = f(bold=(j == 9))
            c.alignment = Alignment(horizontal="center") if j <= 3 else Alignment()
            if mo not in scored:
                c.fill = NA_FILL
        for j in (4,):
            ws.cell(row=r, column=j).number_format = "#,##0"
        for j in (5, 6, 7, 8):
            ws.cell(row=r, column=j).number_format = "#,##0;(#,##0);-"
        for j in (9, 10, 11, 12):
            ws.cell(row=r, column=j).number_format = "0.0%"
        ws.cell(row=r, column=13).number_format = "0.0;-0.0;-"
    return hr + len(months) + 2


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--focus-only", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    run_dir, man, fc = latest_final()
    focus = load_focus()
    last_closed, _ = detect_last_closed(load_sales(), focus, strict=False)
    months = [m for m in sorted(fc.Forecast_Month.unique())]
    act = actual_table(last_closed)
    scored = [f"{m // 100}-{m % 100:02d}" for m in sorted(act.YM.unique())]

    names = pd.read_excel(C.ROOT / "data" / "Master Data" / "Agency map.xlsx").rename(columns={"Code": "ItemCode"})
    names["ItemCode"] = pd.to_numeric(names.ItemCode, errors="coerce")
    names = names.dropna(subset=["ItemCode"]).astype({"ItemCode": int}).set_index("ItemCode")
    status_map = {1: "Active", 2: "To be discontinued", 3: "Temp. discontinued", 4: "Discontinued/other"}
    raw = load_sales()
    status = raw.sort_values("YM").groupby("ItemCode")["Statusnumber"].last().map(status_map) \
        if "Statusnumber" in raw.columns else pd.Series(dtype=str)

    def enrich(d):
        d = d.copy()
        d["Product"] = d.ItemCode.map(names["Name"]).fillna("(not in master)")
        d["Agency"] = d.ItemCode.map(names["AgencyName"]).fillna("(not in master)")
        d["Status"] = d.ItemCode.map(status).fillna("Unknown")
        d = d.merge(act, left_on=["ItemCode", "Target_YM"], right_on=["ItemCode", "YM"], how="left")
        d["Avail"] = d.Actual.notna().astype(int)
        d.loc[d.Used_Model == "COLD_START", "Avail"] = 0
        return d.sort_values(["ItemCode", "h"]).reset_index(drop=True)

    fcf = enrich(fc.assign(h=fc.Horizon.str[2:].astype(int)))
    nff = None
    if not a.focus_only:
        nf = nonfocus_forecast(run_dir, focus)
        nff = enrich(nf)

    wb = Workbook()
    ws = wb.active
    ws.title = "Read Me"
    ws.column_dimensions["A"].width = 110
    sel = man["selected_config"]
    lines = [
        ("Honest July-2026 forecast report - Net_Sales_Qty", f(bold=True, size=14)),
        (f"Generated {datetime.now():%Y-%m-%d %H:%M} from final run {run_dir.name}", f(italic=True)),
        ("", f()),
        ("WHAT 'HONEST' MEANS HERE", f(bold=True)),
        (f"- The models were trained only on data up to {ORIGIN // 100}-{ORIGIN % 100:02d}. Nothing after July 2026 was used.", f()),
        ("- Model settings were chosen beforehand on 2025-07..2026-06 (dev mode) and frozen; Aug-Oct were not used to tune.", f()),
        ("- Leakage check (tools/verify_no_leakage.py): deleting or corrupting all rows after July changes these forecasts by 0 units.", f()),
        (f"- Focus forecasts are the saved final-run file, verified by SHA-256 {man['forecast_sha256'][:16]}...", f()),
        ("", f()),
        ("SHEETS", f(bold=True)),
        ("- Summary: accuracy per horizon (all values are formulas over the detail sheets).", f()),
        ("- Focus by SKU: one row per focus SKU, forecasts M+1..M+6, actuals and abs error % where available.", f()),
        ("- Focus detail: one row per SKU x month, incl. MA3/MA6 baselines; error columns are formulas.", f()),
        ("- Non-Focus by SKU / Non-Focus detail: EXPERIMENTAL (see below)." if nff is not None else "- Non-focus SKUs: not included (--focus-only).", f()),
        ("", f()),
        ("DEFINITIONS", f(bold=True)),
        (f"- Target: {C.TARGET_COL} = invoices - returns. Months where returns exceeded invoices count as 0 demand.", f()),
        ("- WAPE = sum |forecast - actual| / sum actual, over SKU-months with an actual. Lower is better.", f()),
        ("- Bias = (sum forecast - sum actual) / sum actual. Positive = over-forecast.", f()),
        ("- MA3 / MA6 = average of the last 3 / 6 months before the origin (simple baselines to beat).", f()),
        (f"- Actuals available for: {', '.join(scored)}. Later months show forecasts only (no actuals yet).", f()),
        ("- Status (today) is the CURRENT product status from sales.csv, shown for information. It was NOT used by the model.", f()),
        ("- SKU 612103 has no sales history: shown as COLD_START with 0, excluded from accuracy.", f()),
        ("", f()),
        ("MODEL", f(bold=True)),
        (f"- Global LightGBM, one model per horizon; config {sel['config_name']} {sel['config']}.", f()),
        (f"- Blend weight on the model (rest = MA3) per horizon: {sel['blend']}.", f()),
    ]
    if nff is not None:
        lines += [
            ("", f()),
            ("NON-FOCUS SKUs - EXPERIMENTAL", f(bold=True, color="9C5700")),
            ("- Produced by one extra model trained on focus + non-focus history up to July 2026 with the same frozen settings.", f()),
            ("- Leakage-free (same cutoff), but this setup was NOT validated in dev mode like the focus model. Treat as indicative.", f()),
            ("- Non-focus SKUs are not in Budget.xlsx, so they are not part of the planner universe.", f()),
        ]
    for i, (txt, fnt) in enumerate(lines, 1):
        c = ws.cell(row=i, column=1, value=txt)
        c.font = fnt
        c.alignment = Alignment(wrap_text=True)

    wd = wb.create_sheet("Focus detail")
    f1, l1 = write_detail(wd, fcf, None)
    write_wide(wb.create_sheet("Focus by SKU"), fcf, months, scored, None)
    if nff is not None:
        banner = "EXPERIMENTAL - non-focus SKUs (not validated like the focus model; leakage-free, trained on data <= Jul 2026)"
        wn = wb.create_sheet("Non-Focus detail")
        f2, l2 = write_detail(wn, nff, banner)
        write_wide(wb.create_sheet("Non-Focus by SKU"), nff, months, scored, banner)

    ss = wb.create_sheet("Summary", 1)
    for j, w in enumerate([9, 12, 9, 11, 15, 15, 15, 15, 11, 11, 11, 11, 13], 1):
        ss.column_dimensions[get_column_letter(j)].width = w
    ss.cell(row=1, column=1, value="July-2026 origin forecast - accuracy summary (Net_Sales_Qty)").font = f(bold=True, size=14)
    ss.cell(row=2, column=1, value="Trained on data up to 2026-07 only. Grey rows: no actuals yet. All numbers are formulas over the detail sheets.").font = f(italic=True)
    nxt = summary_block(ss, 4, f"FOCUS SKUs ({fcf.ItemCode.nunique()}) - validated model", "Focus detail",
                        f1, l1, months, scored)
    if nff is not None:
        summary_block(ss, nxt + 1, f"NON-FOCUS SKUs ({nff.ItemCode.nunique()}) - EXPERIMENTAL", "Non-Focus detail",
                      f2, l2, months, scored, note="Not validated like the focus model. Indicative only.")
    ss.freeze_panes = "A4"

    out = Path(a.out) if a.out else ROOT / "Forecast_Net" / "outputs" / f"July2026_Forecast_Report_{date.today():%Y%m%d}.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print(f"[report] saved -> {out}")
    print("[report] open it in Excel (values calculate on open).")


if __name__ == "__main__":
    main()
