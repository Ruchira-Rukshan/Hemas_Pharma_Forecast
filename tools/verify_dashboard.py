"""Check that the running dashboard backend shows the real data.

    (backend running: start.bat or `cd backend && python app.py`)
    python tools/verify_dashboard.py

Compares, for EVERY SKU the backend returns:
  * Insights page  : last / current month actual  vs  sales.csv Net Sales (negatives -> 0)
  * Forecast page  : next-month forecast and last actual for sample SKUs  vs  the latest
                     production forecast file and sales.csv
Prints PASS / FAIL per check and lists mismatches. Read-only: changes nothing.
"""
import glob
import json
import sys

# Windows consoles are often cp1252 and crash on characters such as the arrow in log messages.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net.data_prep import active_skus, detect_last_closed, load_focus, load_sales  # noqa: E402

API = "http://127.0.0.1:5001/api"
TOL = 0.5          # units


def get(path, body=None):
    req = urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"HTTP {e.code}: {body}") from None


def ym_label(ym):
    return f"{ym // 100}-{ym % 100:02d}"


def main():
    ok_all = True
    try:
        get("/forecast/agencies")
    except Exception as e:
        sys.exit(f"Backend not reachable at {API} ({e}). Start it first (start.bat).")

    sales = load_sales()
    last, _ = detect_last_closed(sales, load_focus(), strict=False)
    prev = int(pd.Period(ym_label(last), "M").__sub__(1).strftime("%Y%m"))
    net = sales.assign(y=sales.Net_Sales_Qty.clip(lower=0)).set_index(["ItemCode", "YM"]).y
    print(f"Last closed month in sales.csv: {ym_label(last)}")

    # ---------------------------------------------------------------- Insights ----
    res = get("/insights/results")
    rows = pd.DataFrame(res.get("rows", []))
    if rows.empty:
        print("[Insights] FAIL: no results. Click 'Run Engine' on the Insights page, then rerun this check.")
        ok_all = False
    else:
        upto = str(rows.get("Data_Available_Upto", pd.Series(["?"])).iloc[0])
        same_month = upto.startswith(pd.Period(ym_label(last), "M").strftime("%b %Y")) or upto == ym_label(last)
        print(f"[Insights] data up to: {upto} -> {'PASS' if same_month else 'FAIL (stale: click Run Engine)'}")
        ok_all &= same_month
        rows["ItemCode"] = pd.to_numeric(rows.ItemCode, errors="coerce")
        rows = rows.dropna(subset=["ItemCode"]).astype({"ItemCode": int})
        cur = rows.ItemCode.map(lambda k: net.get((k, last)))
        prv = rows.ItemCode.map(lambda k: net.get((k, prev)))
        d1 = (pd.to_numeric(rows.Current_Month_Secondary_Sales, errors="coerce") - cur).abs()
        d2 = (pd.to_numeric(rows.Last_Month_Secondary_Sales, errors="coerce") - prv).abs()
        bad = rows[(d1 > TOL) | (d2 > TOL)]
        print(f"[Insights] actuals: {len(rows) - len(bad)} of {len(rows)} SKUs match sales.csv -> "
              f"{'PASS' if bad.empty else 'FAIL'}")
        if not bad.empty:
            ok_all = False
            print(bad[["ItemCode", "Last_Month_Secondary_Sales", "Current_Month_Secondary_Sales"]].head(10).to_string(index=False))
        tot = pd.to_numeric(rows.Current_Month_Secondary_Sales, errors="coerce").sum()
        print(f"[Insights] total actual shown {tot:,.0f} vs sales.csv {cur.sum():,.0f}")
        if "Forecast_Source" in rows:
            print(f"[Insights] 'Current forecast' column source: {rows.Forecast_Source.value_counts().to_dict()}")
        fr = pd.DataFrame(res.get("forecast_rows", []))
        if "Current_Forecast_Qty" in rows and "Model_Forecast_Qty" in fr:
            a_, b_ = pd.to_numeric(rows.Current_Forecast_Qty, errors="coerce").sum(), pd.to_numeric(fr.Model_Forecast_Qty, errors="coerce").sum()
            good = abs(a_ - b_) <= TOL * max(len(rows), 1)
            print(f"[Insights] current forecast {a_:,.0f} = model forecast {b_:,.0f} -> {'PASS' if good else 'FAIL'}")
            ok_all &= good
        if "Next_Month_Forecast_Qty" in rows:
            lat = pd.read_csv(ROOT / "backend" / "data" / "outputs" / "forecast_latest.csv")
            a_, b_ = pd.to_numeric(rows.Next_Month_Forecast_Qty, errors="coerce").sum(), lat.Forecast_Qty.sum()
            good = abs(a_ - b_) <= TOL * max(len(rows), 1)
            print(f"[Insights] next-month forecast {a_:,.0f} = latest published {b_:,.0f} -> {'PASS' if good else 'FAIL'}")
            ok_all &= good

    # ---------------------------------------------------------------- Forecast ----
    runs = sorted(glob.glob(str(ROOT / "Forecast_Net" / "outputs" / "production" / "production_*" / "manifest.json")))
    man = json.loads(Path(runs[-1]).read_text())
    fc = pd.read_csv(Path(runs[-1]).parent / man["forecast_file"])
    m1 = fc[fc.Horizon == "M+1"].set_index("ItemCode")
    act = sorted(active_skus() & set(m1.index))
    sample = [k for k in (602561, 600462, 612176, 607316, 600660) if k in act] + act[:5]
    fails = 0
    for k in sample:
        try:
            dd = get("/forecast/dashboard", {"item_code": str(k)})["data"]
        except Exception as e:
            print(f"[Forecast] {k}: request failed ({e})")
            fails += 1
            continue
        f_ok = abs(float(dd.get("next_month_forecast") or 0) - float(m1.loc[k, "Forecast_Qty"])) <= TOL
        a_ok = abs(float(dd.get("current_month_actual") or 0) - float(net.get((k, last), 0))) <= TOL
        fails += (not f_ok) + (not a_ok)
        print(f"[Forecast] {k}: forecast {dd.get('next_month_forecast')} vs file {m1.loc[k, 'Forecast_Qty']:.2f} "
              f"{'ok' if f_ok else 'MISMATCH'} | actual {dd.get('current_month_actual')} vs sales.csv "
              f"{net.get((k, last), 0):.0f} {'ok' if a_ok else 'MISMATCH'}")
    print(f"[Forecast] {'PASS' if fails == 0 else 'FAIL'} ({len(sample)} SKUs checked against {Path(runs[-1]).parent.name})")
    ok_all &= fails == 0
    if not ok_all and fails and sample:
        print("\nHINT: if the errors say \"Missing optional dependency\", the backend runs under a Python without that package.\n"
              "      Close the backend window, then in THIS prompt: cd backend && python app.py  (or: python -m pip install openpyxl)")
    print("\nRESULT:", "PASS - dashboard shows the real data." if ok_all else "FAIL - see lines above.")


if __name__ == "__main__":
    main()
