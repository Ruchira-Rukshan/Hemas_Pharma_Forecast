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
    for name in [m for m in sys.modules if m.startswith("Forecast_Net.") and m not in _KEEP]:
        del sys.modules[name]


def _prev_month(ym: int) -> int:
    return ym - 1 if ym % 100 > 1 else (ym // 100 - 1) * 100 + 12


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
    os.environ["FORECAST_MAX_MONTH"] = str(max_train_month or "")
    os.environ.setdefault("FORECAST_MLFLOW_EXPERIMENT", mlflow_experiment)
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    output_root.mkdir(parents=True, exist_ok=True)
    _fresh_imports()

    report = {"data_dir": str(data_dir), "inputs": dio.materialize_inputs(spark, data_dir)}
    print("[job] inputs read:", json.dumps({k: v["rows"] for k, v in report["inputs"]["tables"].items()}))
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

    # score the forecast made one month earlier (its first month has now closed)
    prev = _prev_month(int(latest["origin"]))
    scores = None
    if list((C.OUTPUT_ROOT / "production").glob(f"production_{prev}_*/manifest.json")):
        try:
            run_forecast.main(["score", "--origin", str(prev)])
            import pandas as pd
            ls = pd.read_csv(C.OUTPUT_ROOT / "live_scores.csv")
            last = ls[ls.run.str.startswith(f"production_{prev}_")].run.max()
            scores = ls[ls.run == last]
            report["scored_run"] = last
        except SystemExit as e:                     # e.g. month not closed yet: report, do not fail the job
            report["score_skipped"] = str(e)
    else:
        report["score_skipped"] = f"no production run for origin {prev} yet (first month on Databricks)"

    _, _, meta, stem = exceptions.main([])
    shortages_csv = Path(f"{stem}.csv")
    report["shortages"] = meta.get("counts")

    mlf = run_dir / "mlflow_run.json"
    mlflow_run_id = json.loads(mlf.read_text())["run_id"] if mlf.exists() else None
    report["delta"] = dio.write_outputs(spark, run_dir, output_schema, shortages_csv, mlflow_run_id)
    if scores is not None:
        report["delta"]["scores"] = dio.write_scores(spark, scores, output_schema)
    print("[job] done:", json.dumps(report, default=str, indent=2))
    return report
