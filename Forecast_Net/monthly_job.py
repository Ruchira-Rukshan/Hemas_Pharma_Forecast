"""The monthly Databricks job, start to finish (called by databricks/run_monthly.py).

  1. read every input table into a temporary working folder        (databricks_io.materialize_inputs)
  2. rebuild the supply files from the GRN / PO tables               (build_supply)
  3. production forecast, logged to MLflow                           (run_forecast production)
  4. score the previous month's forecast now that its month closed   (run_forecast score)
  5. shortage list                                                    (exceptions)
  6. write forecast, shortages and scores to Delta tables            (databricks_io.write_*)

Run history (manifests, final-check log, live scores) is kept under `output_root`, a Unity Catalog
Volume, so next month's run can score this month's forecast.

Like databricks_io, this module imports Forecast_Net.config only after the environment is set.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from . import databricks_io as dio

_KEEP = {"Forecast_Net", "Forecast_Net.databricks_io", "Forecast_Net.monthly_job"}


def _fresh_imports():
    """Forget already-imported Forecast_Net modules so config re-reads the environment
    (matters when the notebook is run twice in one Python session)."""
    pkg = sys.modules.get("Forecast_Net")
    for name in [m for m in sys.modules if m.startswith("Forecast_Net.") and m not in _KEEP]:
        del sys.modules[name]
        # `from . import config` returns the package attribute if it exists, so drop that too;
        # otherwise a second run in the same session keeps the first run's settings
        short = name.split(".", 1)[1]
        if pkg is not None and "." not in short and hasattr(pkg, short):
            delattr(pkg, short)


def _prev_month(ym: int) -> int:
    return ym - 1 if ym % 100 > 1 else (ym // 100 - 1) * 100 + 12


def _months_between(a: int, b: int) -> int:
    """b - a in months, for YYYYMM integers."""
    return (b // 100 - a // 100) * 12 + (b % 100 - a % 100)


def effective_cap(max_train_month: str, snapshot_month: str | None) -> tuple[str, str]:
    """The training cap holds ONE month out for testing while the month after it is still open
    (November 2026 while December was running). Once the snapshot is two or more months past the
    cap, that test month has a closed month after it, so the cap lifts by itself.
    Returns (cap to use, note)."""
    cap = str(max_train_month or "").strip()
    if not cap:
        return "", "no training cap"
    if not snapshot_month or not str(snapshot_month).isdigit():
        return cap, f"training cap {cap} kept (snapshot month unknown)"
    if _months_between(int(cap), int(snapshot_month)) >= 2:
        return "", f"training cap {cap} lifted: snapshot {snapshot_month} has closed months after the test month"
    return cap, f"training cap {cap} kept: month {int(cap) + 1 if int(cap) % 100 < 12 else (int(cap) // 100 + 1) * 100 + 1} is test-only until the next month closes"


def score_history(run_forecast, output_root: Path, origin: int, months_back: int = 6):
    """Score every earlier production run (latest committed run per origin, up to `months_back`
    months before `origin`) whose forecast months have closed since. Re-scoring replaces rows."""
    import pandas as pd
    done, skipped = [], {}
    origins = set()
    for m in (Path(output_root) / "production").glob("production_*_*/manifest.json"):
        o = int(m.parent.name.split("_")[1])
        if o != origin and 0 < _months_between(o, origin) <= months_back:
            origins.add(o)
    for o in sorted(origins):
        try:
            run_forecast.main(["score", "--origin", str(o)])
            done.append(o)
        except SystemExit as e:                     # e.g. nothing closed yet: report, do not fail the job
            skipped[o] = str(e)
    scores = None
    log = Path(output_root) / "live_scores.csv"
    if done and log.exists():
        ls = pd.read_csv(log)
        runs = [ls[ls.run.str.startswith(f"production_{o}_")].run.max() for o in done]
        scores = ls[ls.run.isin([r for r in runs if isinstance(r, str)])]
    return scores, done, skipped


def earlier_runs(output_root: Path, origin: int, months_back: int = 6) -> list:
    """Latest committed production run folder for each origin 1..months_back months before `origin`."""
    best = {}
    for m in (Path(output_root) / "production").glob("production_*_*/manifest.json"):
        o = int(m.parent.name.split("_")[1])
        if o != origin and 0 < _months_between(o, origin) <= months_back:
            if o not in best or m.parent.name > best[o].name:
                best[o] = m.parent
    return [best[o] for o in sorted(best)]


def run(spark, repo_root, output_root, output_schema: str = dio.OUTPUT_SCHEMA_DEFAULT,
        contract_po_table: str = "", lead_time_table: str = "", max_train_month: str = "202610",
        mode: str = "monthly", data_dir=None, mlflow_experiment: str = "/Shared/hemas_forecast_net") -> dict:
    """mode: 'monthly' (all steps) or 'inputs_only' (step 1 only, to test table access)."""
    repo_root, output_root = Path(repo_root), Path(output_root)
    data_dir = Path(data_dir) if data_dir else Path(tempfile.mkdtemp(prefix="forecast_net_inputs_"))
    if contract_po_table:
        os.environ["FORECAST_TABLE_CONTRACT_PO"] = contract_po_table
    if lead_time_table:
        os.environ["FORECAST_TABLE_LEAD_TIME"] = lead_time_table
    os.environ.update(dio.env_for(data_dir, output_root, repo_root))
    os.environ.setdefault("FORECAST_MLFLOW_EXPERIMENT", mlflow_experiment)
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    output_root.mkdir(parents=True, exist_ok=True)

    report = {"data_dir": str(data_dir), "inputs": dio.materialize_inputs(spark, data_dir)}
    print("[job] inputs read:", json.dumps({k: v["rows"] for k, v in report["inputs"]["tables"].items()}))
    cap, note = effective_cap(max_train_month, report["inputs"].get("snapshot_month"))
    os.environ["FORECAST_MAX_MONTH"] = cap
    report["training_cap"] = note
    print(f"[job] {note}")
    _fresh_imports()                                # config reads the environment set above
    if mode == "inputs_only":
        return report

    from . import build_supply, exceptions, run_forecast
    from . import config as C

    build_supply.main(["--raw", str(C.RAW_SUPPLY_DIR), "--out", str(C.DATA_DIR)])
    run_forecast.main(["production"])
    latest = json.loads((C.OUTPUT_ROOT / "production" / "latest.json").read_text())
    run_dir = C.OUTPUT_ROOT / latest["run_dir"]
    report["production_run"] = run_dir.name
    report["origin"] = latest["origin"]

    # score earlier forecasts whose months have closed since (e.g. Oct-2026 forecast on Nov and Dec)
    scores, done, skipped = score_history(run_forecast, C.OUTPUT_ROOT, int(latest["origin"]))
    report["scored_origins"] = done
    if skipped:
        report["score_skipped"] = skipped
    if not done and not skipped:
        report["score_skipped"] = "no earlier production run yet (first month on Databricks)"

    _, _, meta, stem = exceptions.main([])
    shortages_csv = Path(f"{stem}.csv")
    report["shortages"] = meta.get("counts")

    mlf = run_dir / "mlflow_run.json"
    mlflow_run_id = json.loads(mlf.read_text())["run_id"] if mlf.exists() else None
    report["delta"] = dio.write_outputs(spark, run_dir, output_schema, shortages_csv, mlflow_run_id)
    if scores is not None:
        report["delta"]["scores"] = dio.write_scores(spark, scores, output_schema)
    earlier = earlier_runs(C.OUTPUT_ROOT, int(latest["origin"]))
    if earlier:
        report["delta"]["earlier_forecasts"] = dio.write_earlier_forecasts(spark, earlier, output_schema)
    print("[job] done:", json.dumps(report, default=str, indent=2))
    return report
