"""Publish the latest committed production forecast to the backend/dashboard.

    python -m Forecast_Net.publish                  # default: backfill 6 past M+1 forecasts
    python -m Forecast_Net.publish --backfill 12
    python -m Forecast_Net.publish --backfill 0     # skip backfill

What it does (all inside backend.engines.forecast_orchestrator.publish_forecast_net_now):
  1. rebuilds data/legacy_history_latest.csv.gz (Net Sales, stamped) at the run's origin
  2. rebuilds the backend history files the dashboard charts read
  3. writes forecast_latest.csv (M+1) and forecast_horizon_latest.csv (M+1..M+6)
  4. adds past M+1 forecasts (backfill) so charts can show forecast vs actual
  5. rebuilds trend / combined / master-mapped files with the existing backend code
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from . import config as C
from .data_prep import prepare_history, sha256_file
from .model import add_cold_start, build_features, forecast_origin


def latest_production_run() -> tuple[Path, dict, pd.DataFrame]:
    """Committed, hash-verified latest production run."""
    ptr = C.OUTPUT_ROOT / "production" / "latest.json"
    if not ptr.exists():
        raise FileNotFoundError("No production run yet. Run: python -m Forecast_Net.run_forecast production")
    p = json.loads(ptr.read_text())
    run_dir = Path(p["run_dir"])
    if not run_dir.is_absolute():
        run_dir = C.OUTPUT_ROOT / run_dir
    man = json.loads((run_dir / "manifest.json").read_text())
    if man.get("status") != "COMMITTED":
        raise RuntimeError(f"{run_dir.name} is not a committed run")
    f = run_dir / man["forecast_file"]
    if sha256_file(f) != man["forecast_sha256"]:
        raise RuntimeError(f"{f} was modified after commit (hash mismatch)")
    return run_dir, man, pd.read_csv(f)


def backfill_m1(origin: int, months: int) -> pd.DataFrame:
    """Next-month forecasts made at each of the `months` origins before `origin`.

    Each one uses only data <= its own origin (same frozen config), so they are
    genuine out-of-sample forecasts. Cached per origin + config.
    """
    if months <= 0:
        return pd.DataFrame()
    from .run_forecast import _load_selected
    sel = _load_selected()
    tag = sel["created_at_utc"].replace(":", "").replace("-", "")[:15]
    cache = C.OUTPUT_ROOT / "backfill"
    cache.mkdir(parents=True, exist_ok=True)
    t0 = (origin // 100) * 12 + origin % 100 - 1
    out = []
    for i in range(months, 0, -1):
        t = t0 - i
        o = (t // 12) * 100 + t % 12 + 1
        scope_tag = "active" if C.SCOPE == "active" else "focus"
        path = cache / f"m1_{o}_{tag}_{scope_tag}.csv"
        if path.exists():
            out.append(pd.read_csv(path))
            continue
        if C.SCOPE == "active":       # same scope and age rules as production, as of that origin
            from .data_prep import load_sales
            from .scope import apply_age_rules, forecast_universe
            codes, _ = forecast_universe(load_sales(), o)
            h, focus, _ = prepare_history(o, codes=codes)
        else:
            h, focus, _ = prepare_history(o)
        feat = build_features(h)
        fc = forecast_origin(feat, o, sel["config"], (1,), sel["blend"])
        fc = add_cold_start(fc, focus, o, (1,))
        if C.SCOPE == "active":
            fc = apply_age_rules(fc, feat, o)
        fc.to_csv(path, index=False)
        out.append(fc)
        print(f"[publish] backfill M+1 from origin {o}: {fc.Forecast_Qty.sum():,.0f} units")
    return pd.concat(out, ignore_index=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backfill", type=int, default=6, help="past months of M+1 forecasts to add (default 6)")
    a = ap.parse_args(argv)
    backend = C.ROOT / "backend"
    for p in (str(backend), str(C.ROOT)):
        if p not in sys.path:
            sys.path.insert(0, p)
    from engines.forecast_orchestrator import publish_forecast_net_now
    payload, status = publish_forecast_net_now(backfill_months=a.backfill)
    print(json.dumps(payload, indent=2, default=str))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
