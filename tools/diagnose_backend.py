"""Collect the facts needed to debug the dashboard backend. Read-only.

    python tools/diagnose_backend.py > diagnose.txt
(then send diagnose.txt)
"""
import json
import os
import platform
import sys

# Windows consoles are often cp1252 and crash on characters such as the arrow in log messages.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
for p in (str(BACKEND), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
os.chdir(BACKEND)


def step(name, fn):
    print(f"\n=== {name}")
    try:
        out = fn()
        if out is not None:
            print(out)
    except Exception:
        traceback.print_exc(file=sys.stdout)


def versions():
    import numpy, pandas
    return {"python": platform.python_version(), "pandas": pandas.__version__, "numpy": numpy.__version__,
            "os": platform.platform()}


def scope():
    from services.active_scope import active_codes, active_only
    a = active_codes()
    return {"active_only": active_only(), "active_count": len(a), "sample": sorted(a)[:5],
            "types": sorted({type(x).__name__ for x in a})}


def lists():
    from services.forecast_service import load_budget_item_codes, load_focus_item_codes
    from services.sku_master_service import load_sku_master_full
    f, b, m = load_focus_item_codes(), load_budget_item_codes(), load_sku_master_full()
    return {"focus": len(f), "focus_sample": f[:3], "budget": len(b), "budget_sample": b[:3],
            "master": len(m), "master_cols": list(m.columns), "master_dtypes": {c: str(t) for c, t in m.dtypes.items()},
            "master_sample": m.head(3).to_dict("records")}


def budget_lookup():
    import pandas as pd
    from engines import insights_engine as ie
    latest = pd.Timestamp("2026-10-01")
    out = ie.load_budget_lookup(latest)
    if isinstance(out, tuple):
        out = out[0]
    return {"type": type(out).__name__, "rows": len(out) if hasattr(out, "__len__") else None,
            "head": out.head(3).to_dict("records") if hasattr(out, "head") else str(out)[:300]}


def dashboard():
    from app import create_app
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = True
    c = app.test_client()
    r = c.post("/api/forecast/dashboard", json={"item_code": "602561"})
    j = r.get_json(silent=True) or {}
    return {"status": r.status_code, "success": j.get("success"), "error": j.get("error"),
            "next_month_forecast": (j.get("data") or {}).get("next_month_forecast")}


step("versions", versions)
step("active scope", scope)
step("SKU lists", lists)
step("insights budget lookup", budget_lookup)
step("forecast dashboard 602561 (full traceback if it fails)", dashboard)
