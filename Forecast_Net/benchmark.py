"""Model benchmarking and SKU diagnostics on DEV origins only (never sees Aug-Oct 2026).

    python -m Forecast_Net.benchmark stats          # statistical methods (fast)
    python -m Forecast_Net.benchmark lgbm_base      # current production model
    python -m Forecast_Net.benchmark lgbm_tweedie   # LightGBM, Tweedie loss
    python -m Forecast_Net.benchmark lgbm_joint     # LightGBM trained on ALL SKUs' history
    python -m Forecast_Net.benchmark classes        # SKU demand-pattern classes per origin

Each part caches outputs/benchmark/dev_<part>.csv.gz with one row per
(origin, SKU, horizon): forecast + actual. Analysis lives in Forecast_Net/diagnostics.py.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from .data_prep import load_focus, load_sales, prepare_history, t_to_ym, ym_to_t
from .model import build_features, forecast_origin

OUT = C.OUTPUT_ROOT / "benchmark"
CUTOFF = C.FINAL_CHECK_CUTOFF


def _cells():
    """(origin, horizons) pairs whose targets are all <= the dev cutoff."""
    return [(o, [k for k in C.HORIZONS if t_to_ym(ym_to_t(o) + k) <= CUTOFF]) for o in C.DEV_ORIGINS]


def _wide(h: pd.DataFrame) -> pd.DataFrame:
    return h.pivot(index="ItemCode", columns="t", values="y")        # NaN before first sale


# ---------------------------------------------------------------- classes ----
def classify(wide: pd.DataFrame, ot: int) -> pd.DataFrame:
    """Demand pattern per SKU using only months <= origin (Syntetos-Boylan ADI / CV^2)."""
    cols = [c for c in wide.columns if ot - 23 <= c <= ot]
    w = wide[cols]
    rows = []
    for sku, s in w.iterrows():
        s = s.dropna().to_numpy()
        n = len(s)
        nz = s[s > 0]
        adi = n / len(nz) if len(nz) else np.inf
        cv2 = (nz.std() / nz.mean()) ** 2 if len(nz) > 1 and nz.mean() > 0 else 0.0
        if len(nz) == 0:
            pat = "no_sales"
        elif adi < 1.32:
            pat = "smooth" if cv2 < 0.49 else "erratic"
        else:
            pat = "intermittent" if cv2 < 0.49 else "lumpy"
        last3 = s[-3:].mean() if n >= 3 else np.nan
        prior = s[-15:-3].mean() if n >= 6 else np.nan
        collapsed = bool(n >= 6 and prior > 0 and last3 < 0.2 * prior)
        rows.append(dict(ItemCode=sku, months_24=n, adi=adi, cv2=cv2, pattern=pat,
                         last12=s[-12:].sum(), collapse_ratio=(last3 / prior) if prior and prior > 0 else np.nan,
                         collapsed=collapsed))
    d = pd.DataFrame(rows)
    d = d.sort_values("last12", ascending=False)
    cum = d["last12"].cumsum() / max(d["last12"].sum(), 1)
    d["abc"] = np.where(cum <= 0.80, "A", np.where(cum <= 0.95, "B", "C"))
    hist = wide.loc[d.ItemCode, [c for c in wide.columns if c <= ot]].notna().sum(axis=1).to_numpy()
    d["history_months"] = hist
    return d


# ------------------------------------------------------------- statistical ----
def _ses(s, alpha):
    lvl = s[0]
    for x in s[1:]:
        lvl = alpha * x + (1 - alpha) * lvl
    return lvl


def _ses_auto(s):
    best, bl = np.inf, s.mean()
    for a in (0.1, 0.2, 0.3, 0.5):
        lvl, err = s[0], 0.0
        for x in s[1:]:
            err += abs(x - lvl)
            lvl = a * x + (1 - a) * lvl
        if err < best:
            best, bl = err, lvl
    return bl


def _croston(s, alpha=0.1, variant="croston"):
    nz = np.flatnonzero(s > 0)
    if len(nz) == 0:
        return 0.0
    z, p, q = s[nz[0]], float(nz[0] + 1), 1
    for x in s[nz[0] + 1:]:
        if x > 0:
            z = alpha * x + (1 - alpha) * z
            p = alpha * q + (1 - alpha) * p
            q = 1
        else:
            q += 1
    f = z / p
    return f * (1 - alpha / 2) if variant == "sba" else f


def _tsb(s, a=0.1, b=0.1):
    nz = s[s > 0]
    if len(nz) == 0:
        return 0.0
    z, pr = nz[0], (s > 0).mean()
    for x in s:
        pr = b * (x > 0) + (1 - b) * pr
        if x > 0:
            z = a * x + (1 - a) * z
    return pr * z


def run_stats():
    h, _, _ = prepare_history(CUTOFF)
    wide = _wide(h)
    rows = []
    for o, hz in _cells():
        ot = ym_to_t(o)
        past = wide[[c for c in wide.columns if c <= ot]]
        past = past[past[ot].notna()]
        for sku, s in past.iterrows():
            s = s.dropna().to_numpy()
            last24 = s[-24:]
            base = {
                "Naive": s[-1], "MA3": s[-3:].mean(), "MA6": s[-6:].mean(), "MA12": s[-12:].mean(),
                "SES": _ses_auto(last24) if len(last24) > 2 else s.mean(),
                "Croston": _croston(last24), "SBA": _croston(last24, variant="sba"), "TSB": _tsb(last24),
            }
            for k in hz:
                tt = ot + k
                sn = wide.at[sku, tt - 12] if (tt - 12) in wide.columns else np.nan
                vals = dict(base, SeasonalNaive=sn if not np.isnan(sn) else s[-12:].mean())
                for m, v in vals.items():
                    rows.append((o, sku, k, m, max(float(v), 0.0)))
    df = pd.DataFrame(rows, columns=["Origin_YM", "ItemCode", "h", "Method", "Forecast"])
    return _attach_actual(df, wide)


def _attach_actual(df, wide):
    long = wide.stack().rename("Actual").reset_index().rename(columns={"t": "tt"})
    df["tt"] = df.Origin_YM.map(ym_to_t) + df.h
    return df.merge(long, on=["ItemCode", "tt"], how="left").drop(columns="tt")


# ------------------------------------------------------------------- LGBM ----
def run_lgbm(variant: str):
    from .run_forecast import _load_selected
    sel = _load_selected()
    cfg = dict(sel["config"])
    focus = load_focus()
    if variant == "lgbm_no_wh":
        cfg["drop_features"] = ["wh_r", "Supply_Constraint_Flag"]
    if variant == "lgbm_no_stock":
        cfg["drop_features"] = ["wh_r", "Supply_Constraint_Flag", "dist_inv_r", "prim_r", "Distributor_Buffer_Flag"]
    supply_variant = variant in ("lgbm_clean", "lgbm_po", "lgbm_clean_po")
    if variant in ("lgbm_clean", "lgbm_clean_po"):
        cfg["clean_stockout_targets"] = True
    if variant in ("lgbm_po", "lgbm_clean_po"):
        from .model import SUPPLY_FEATURES
        cfg["extra_features"] = SUPPLY_FEATURES
    if variant == "lgbm_tweedie":
        cfg.update(objective="tweedie", tweedie_power=1.3)
    if variant == "lgbm_joint":
        raw = load_sales()
        codes = sorted(set(raw.loc[raw.YM <= CUTOFF, "ItemCode"]) | set(focus))
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "all.xlsx"
            pd.DataFrame({"Code": codes}).to_excel(fp, index=False)
            h, _, _ = prepare_history(CUTOFF, focus_path=fp)
    else:
        h, _, _ = prepare_history(CUTOFF)
    feat = build_features(h)
    if supply_variant:
        from .model import add_supply_features
        feat = add_supply_features(feat, pd.read_csv(C.ROOT / "data" / "supply_monthly.csv"))
    out = []
    for o, hz in _cells():
        fc = forecast_origin(feat, o, cfg, hz, None)          # raw model, no MA3 blend
        fc = fc[fc.ItemCode.isin(focus)]
        out.append(fc[["Origin_YM", "ItemCode", "h", "AI_Forecast_Qty"]].rename(columns={"AI_Forecast_Qty": "Forecast"}))
        print(f"  {variant} origin {o} done", flush=True)
    df = pd.concat(out, ignore_index=True)
    df["Method"] = {"lgbm_base": "LGBM", "lgbm_tweedie": "LGBM_Tweedie", "lgbm_joint": "LGBM_AllSKUs",
                    "lgbm_no_wh": "LGBM_NoWHStock", "lgbm_no_stock": "LGBM_NoStockSupply",
                    "lgbm_clean": "B_Clean", "lgbm_po": "C_PO", "lgbm_clean_po": "D_Clean_PO"}[variant]
    wide = _wide(prepare_history(CUTOFF)[0])
    return _attach_actual(df, wide)


def run_classes():
    h, _, _ = prepare_history(CUTOFF)
    wide = _wide(h)
    out = []
    for o in sorted(set(C.DEV_ORIGINS) | {CUTOFF}):
        d = classify(wide, ym_to_t(o))
        d.insert(0, "Origin_YM", o)
        out.append(d)
    return pd.concat(out, ignore_index=True)


def main(argv=None):
    part = (argv or sys.argv[1:] or ["stats"])[0]
    OUT.mkdir(parents=True, exist_ok=True)
    fn = {"stats": run_stats, "classes": run_classes}.get(part) or (lambda: run_lgbm(part))
    df = fn()
    path = OUT / f"dev_{part}.csv.gz"
    df.to_csv(path, index=False)
    print(f"[benchmark] {part}: {len(df):,} rows -> {path}")


if __name__ == "__main__":
    main()
