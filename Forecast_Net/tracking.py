"""MLflow tracking for Forecast_Net runs (works the same locally and on Databricks).

Every `final`, `production` and `score` run becomes one MLflow run with:
  params    mode, origin, cutoff, frozen model settings, blend weights, data file hashes
  metrics   WAPE / bias / 80 % range coverage per horizon (where actuals exist), forecast totals
  artifacts the run folder (forecast CSV, manifest, score files)
  models    production only: the six LightGBM horizon models (model_M1 .. model_M6)

Where runs go:
  MLFLOW_TRACKING_URI set       -> that server (e.g. "databricks")
  on Databricks (no URI set)    -> the workspace tracking server
  locally (no URI set)          -> sqlite file Forecast_Net/outputs/mlflow.db
                                   view with:  mlflow ui --backend-store-uri sqlite:///Forecast_Net/outputs/mlflow.db

Settings (environment variables):
  FORECAST_MLFLOW=0                    turn tracking off
  FORECAST_MLFLOW_EXPERIMENT           experiment name (default hemas_forecast_net; on Databricks
                                       /Shared/hemas_forecast_net)
  FORECAST_MLFLOW_REGISTER=<name>      production only: register the M+1 model under this name,
                                       e.g. pharma_test.frctest.hemas_forecast_net (Unity Catalog)
  FORECAST_MLFLOW_STRICT=1             a tracking failure stops the run (default: warn and continue,
                                       so a tracking outage never blocks the monthly forecast)
"""
from __future__ import annotations

import json
import os
import subprocess
import warnings
from pathlib import Path

import pandas as pd

from . import config as C

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")


def _on_databricks() -> bool:
    return "DATABRICKS_RUNTIME_VERSION" in os.environ


def enabled() -> bool:
    if os.environ.get("FORECAST_MLFLOW", "1") == "0":
        return False
    try:
        import mlflow  # noqa: F401
        return True
    except ImportError:
        return False


def _setup():
    import mlflow
    uri = os.environ.get("MLFLOW_TRACKING_URI")
    if not uri:
        uri = "databricks" if _on_databricks() else f"sqlite:///{(C.OUTPUT_ROOT / 'mlflow.db').as_posix()}"
    mlflow.set_tracking_uri(uri)
    if _on_databricks() or uri.startswith("databricks"):
        mlflow.set_registry_uri("databricks-uc")
    default = "/Shared/hemas_forecast_net" if _on_databricks() else "hemas_forecast_net"
    name = os.environ.get("FORECAST_MLFLOW_EXPERIMENT", default)
    if uri.startswith("sqlite:///") and mlflow.get_experiment_by_name(name) is None:
        # local: keep artifacts next to the database, not in ./mlruns of whatever folder we run from
        db = Path(uri[len("sqlite:///"):])
        mlflow.create_experiment(name, artifact_location=(db.parent / "mlartifacts").resolve().as_uri())
    mlflow.set_experiment(name)
    return mlflow


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=C.ROOT, capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except Exception:
        return None


def _params(man: dict) -> dict:
    sel = man.get("selected_config") or {}
    cfg = sel.get("config") or {}
    data = man.get("data") or {}
    me = data.get("month_end_stock") or {}
    p = {"mode": man.get("mode"), "origin": man.get("origin"), "target_col": man.get("target_col"),
         "config_name": sel.get("config_name"), "selected_config_created": sel.get("created_at_utc"),
         "cutoff": data.get("cutoff"), "sales_sha256": data.get("sales_sha256"),
         "month_end_stock_sha256": me.get("sha256"), "max_train_month": C.MAX_TRAIN_MONTH, "scope": C.SCOPE}
    for k, v in cfg.items():
        p[f"cfg_{k}"] = ",".join(map(str, v)) if isinstance(v, (list, tuple)) else v
    for k, v in (sel.get("blend") or {}).items():
        p[f"blend_M{k}"] = v
    return {k: v for k, v in p.items() if v is not None}


def _key(s: str) -> str:
    """MLflow metric names: letters, digits, _ - . / and space only."""
    return "".join(ch if ch.isalnum() or ch in "_-./" else "_" for ch in str(s)).strip("_")


def scores_to_metrics(sc: pd.DataFrame) -> dict:
    """Long score table (Horizon, Method, WAPE, Bias) -> {'wape_M1': .., 'bias_M1': .., 'wape_M1_MA3': ..}."""
    out = {}
    for _, r in sc.iterrows():
        h = str(r["Horizon"]).replace("+", "")
        meth = str(r.get("Method", "Forecast"))
        suf = "" if meth == "Forecast" else "_" + _key(meth.replace("Forecast (", "").replace(")", "").replace(" ", "_"))
        for col in ("WAPE", "Bias"):
            if col in r and pd.notna(r[col]):
                out[_key(f"{col.lower()}_{h}{suf}")] = float(r[col])
    return out


def log_run(kind: str, run_dir: Path, man: dict, metrics: dict | None = None,
            models: dict | None = None, tags: dict | None = None):
    """Log one finished run. Never raises unless FORECAST_MLFLOW_STRICT=1."""
    if not enabled():
        return None
    try:
        mlflow = _setup()
        with mlflow.start_run(run_name=Path(run_dir).name) as r:
            mlflow.set_tags({"kind": kind, "run_dir": Path(run_dir).name, "git_commit": _git_commit() or "unknown",
                             "databricks": str(_on_databricks()), **(tags or {})})
            mlflow.log_params(_params(man))
            if metrics:
                mlflow.log_metrics({_key(k): float(v) for k, v in metrics.items() if pd.notna(v)})
            mlflow.log_artifacts(str(run_dir), artifact_path="run")
            for k, (booster, feats) in (models or {}).items():    # {horizon: (booster, feature names)}
                import mlflow.lightgbm
                info = mlflow.lightgbm.log_model(booster, name=f"model_M{k}")
                mlflow.log_dict({"horizon": k, "features": feats}, f"features/model_M{k}.json")
                reg = os.environ.get("FORECAST_MLFLOW_REGISTER")
                if reg and k == 1 and kind == "production":
                    mlflow.register_model(info.model_uri, reg)
            print(f"[mlflow] logged {kind} run {r.info.run_id} -> {mlflow.get_tracking_uri()}")
            if kind == "production":                  # lets the Databricks job link Delta rows to this run
                (Path(run_dir) / "mlflow_run.json").write_text(
                    json.dumps({"run_id": r.info.run_id, "experiment_id": r.info.experiment_id}))
            return r.info.run_id
    except Exception as e:  # tracking must not block the monthly forecast
        if os.environ.get("FORECAST_MLFLOW_STRICT") == "1":
            raise
        warnings.warn(f"[mlflow] tracking failed, forecast run is unaffected: {e}")
        return None
