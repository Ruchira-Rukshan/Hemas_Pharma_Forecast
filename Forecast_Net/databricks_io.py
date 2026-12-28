"""Databricks input / output for Forecast_Net.

Inputs: every input is a Unity Catalog table or view. `materialize_inputs` reads them with Spark
into a temporary working folder on the cluster (the shape the forecast code reads), so the
forecast itself runs unchanged. The tables stay the only source; the folder is thrown away.

Outputs: `write_outputs` appends the forecast, the shortage list and the scores of a run to Delta
tables, and refreshes a `_latest` table for each.

This module does NOT import Forecast_Net.config at import time: the run notebook must set the
FORECAST_* environment variables (see `env_for`) before config is imported.

Table names can be changed with environment variables (FORECAST_TABLE_<KEY>), e.g.
FORECAST_TABLE_CONTRACT_PO=pharma_gold.fact.<table>.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

DEFAULT_TABLES = {
    "SALES": "pharma_test.frctest.sales_forecast_input_latest",
    "ITEMS": "pharma_test.frctest.forecast_item_master",
    "GRN": "pharma_test.frctest.forecast_primary_grn",
    "TOBEGRN": "pharma_gold.default.vwtobegrns",
    "OPEN_PO": "pharma_gold.default.vwopenpurchaseorders",
    "CONTRACT_PO": "pharma_test.frctest.forecast_contract_po",   # contract & costing POs (view on sqlserver_dw)
    "LEAD_TIME": "pharma_test.frctest.forecast_lead_time",          # planning period per product (blank = estimate)
}
OUTPUT_SCHEMA_DEFAULT = "pharma_test.frctest"

# Inputs read live from another system (federated SQL Server). Each good read is saved to a Delta
# table; when the live read fails (e.g. FAILED_JDBC.CONNECTION) the job uses that saved copy and
# says so in the run report. Override with FORECAST_SAVED_<KEY>.
DEFAULT_SAVED = {"CONTRACT_PO": "pharma_test.frctest.forecast_contract_po_saved"}

# columns the forecast code reads from each supply input (old file name -> required columns)
RAW_SUPPLY = {
    "GRN": ("PrimaryGRN.csv", ["DocDate", "ItemCode", "Qty", "PurchaseOrderNumber"]),
    "TOBEGRN": ("ToBeGRNs.csv", ["DeliveryDate", "DocDate", "ItemCode", "OpenQty", "UnitOfMeasure", "CreationDate"]),
    "OPEN_PO": ("OpenPurchaseOrders.csv", ["DocNumber", "ProductCode", "DocDate", "ValidityStartDate",
                                           "ValidityEndDate", "DeliveryLineItemEndDate", "PendingQty"]),
    "CONTRACT_PO": ("ConractandCostingPurchaseOrder.csv", ["ItemCode", "PONumber", "POQuantity", "POCreateDate"]),
    "LEAD_TIME": ("LeadTime.csv", ["code", "PlanningPeriodInMonths"]),
}


def tables() -> dict:
    return {k: os.environ.get(f"FORECAST_TABLE_{k}", v) for k, v in DEFAULT_TABLES.items()}


def saved_tables() -> dict:
    return {k: os.environ.get(f"FORECAST_SAVED_{k}", v) for k, v in DEFAULT_SAVED.items()}


def env_for(data_dir: Path, output_root: Path, repo_root: Path) -> dict:
    """Environment variables that point the forecast at the materialized inputs."""
    data_dir, output_root, repo_root = Path(data_dir), Path(output_root), Path(repo_root)
    return {
        "FORECAST_DATA_DIR": str(data_dir),
        "FORECAST_SALES_PATH": str(data_dir / "sales_feed.parquet"),
        "FORECAST_FOCUS": "active",              # product list = active products in the sales table
        "FORECAST_AGENCY_MAP_PATH": str(data_dir / "Master Data" / "item_master.parquet"),
        "FORECAST_NET_OUTPUT": str(output_root),
        "FORECAST_SELECTED_CONFIG": str(repo_root / "Forecast_Net" / "outputs" / "selected_config.json"),
        "FORECAST_YOUNG_INTERVALS": str(repo_root / "Forecast_Net" / "outputs" / "young_intervals.json"),
    }


# ------------------------------------------------------------------ reading ----
MAX_DATE = "2200-12-31"     # stands in for SAP's "no end date" placeholders such as 9999-12-31


def to_pandas(sdf) -> pd.DataFrame:
    """Spark DataFrame -> pandas.
    DECIMAL -> double (pandas would give objects). DATE / TIMESTAMP -> text, as in the old CSV exports:
    pandas cannot hold dates past 2262, and SAP uses 9999-12-31 for "no end date" (e.g. GRN SLEDBBD),
    which made toPandas fail with ArrowInvalid. Years past 2200 become MAX_DATE."""
    try:
        from pyspark.sql import functions as F
        from pyspark.sql.types import DateType, DecimalType, TimestampType
        try:
            from pyspark.sql.types import TimestampNTZType
            date_types = (DateType, TimestampType, TimestampNTZType)
        except ImportError:
            date_types = (DateType, TimestampType)
        for f in sdf.schema.fields:
            c = F.col(f"`{f.name}`")
            if isinstance(f.dataType, DecimalType):
                sdf = sdf.withColumn(f.name, c.cast("double"))
            elif isinstance(f.dataType, date_types):
                # one fixed format per column (like the old CSVs), so pandas parses every row the same way
                if isinstance(f.dataType, DateType):
                    fmt, cap = "yyyy-MM-dd", MAX_DATE
                else:
                    fmt, cap = "yyyy-MM-dd HH:mm:ss.SSS", MAX_DATE + " 00:00:00.000"
                sdf = sdf.withColumn(f.name, F.when(F.year(c) > 2200, F.lit(cap)).otherwise(F.date_format(c, fmt)))
    except ImportError:          # tests use a fake Spark
        pass
    pdf = sdf.toPandas()
    # Serverless (Spark Connect) puts query metrics (PlanMetrics objects) in DataFrame.attrs;
    # pandas then fails to write parquet ("PlanMetrics is not JSON serializable"). Data is unchanged.
    pdf.attrs = {}
    return pdf


def check_columns(df: pd.DataFrame, need: list[str], name: str) -> None:
    missing = [c for c in need if c not in df.columns]
    if missing:
        raise ValueError(f"{name} is missing columns {missing} (has {list(df.columns)[:20]})")


def materialize_inputs(spark, data_dir: Path, names: dict | None = None, saved: dict | None = None) -> dict:
    """Read every input table into `data_dir` in the layout Forecast_Net reads. Returns a summary."""
    names = names or tables()
    saved = saved_tables() if saved is None else saved
    if not names.get("CONTRACT_PO"):
        raise ValueError("No table set for contract & costing purchase orders. Run check c in "
                         "sql/forecast_inputs.sql, then set FORECAST_TABLE_CONTRACT_PO (job parameter "
                         "contract_po_table) to the table it finds.")
    data_dir = Path(data_dir)
    (data_dir / "Master Data").mkdir(parents=True, exist_ok=True)
    (data_dir / "raw_supply").mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()
    summary = {"read_at_utc": now, "tables": {}, "saved_copy_used": {}}

    def read(key):
        df = to_pandas(spark.table(names[key]))
        summary["tables"][key] = {"table": names[key], "rows": len(df)}
        if df.empty:
            raise ValueError(f"{names[key]} returned no rows")
        return df

    sales = read("SALES")
    if "Opening_WH_Available_Qty" not in sales.columns:
        raise ValueError(f"{names['SALES']} is not a sales_forecast_input_v2 table (no Opening_WH_Available_Qty)")
    if "Snapshot_Month" in sales.columns:
        summary["snapshot_month"] = str(sales["Snapshot_Month"].iloc[0])
    sales.to_parquet(data_dir / "sales_feed.parquet", index=False)

    items = read("ITEMS")
    check_columns(items, ["ItemCode", "ItemName", "AgencyCode", "AgencyName"], names["ITEMS"])
    items.rename(columns={"ItemCode": "Code", "ItemName": "Name"}) \
         .drop_duplicates("Code")[["Code", "Name", "AgencyCode", "AgencyName"]] \
         .to_parquet(data_dir / "Master Data" / "item_master.parquet", index=False)

    for key, (fname, need) in RAW_SUPPLY.items():
        if not names.get(key):
            continue                                   # only LEAD_TIME may be empty here
        if key in saved and saved[key]:
            df = _read_or_saved(spark, key, names[key], saved[key], need, now, summary)
        else:
            df = read(key)
            check_columns(df, need, names[key])
        df.to_csv(data_dir / "raw_supply" / fname, index=False)

    (data_dir / "inputs_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary


def _read_or_saved(spark, key, table, saved_table, need, now, summary) -> pd.DataFrame:
    """Live read; on success refresh the saved copy, on failure fall back to it."""
    try:
        df = to_pandas(spark.table(table))
        if df.empty:
            raise ValueError(f"{table} returned no rows")
    except Exception as e:                                  # connection down, view broken, empty
        if not spark.catalog.tableExists(saved_table):
            raise RuntimeError(
                f"Cannot read {table} ({str(e)[:200]}) and there is no saved copy {saved_table} yet. "
                f"Fix the connection and re-run (the first good read creates the saved copy).") from e
        df = to_pandas(spark.table(saved_table))
        at = str(df["Saved_At_UTC"].max()) if "Saved_At_UTC" in df.columns else "unknown"
        df = df.drop(columns=["Saved_At_UTC"], errors="ignore")
        check_columns(df, need, saved_table)
        summary["tables"][key] = {"table": saved_table, "rows": len(df)}
        summary["saved_copy_used"][key] = {"live_table": table, "saved_at_utc": at, "error": str(e)[:300]}
        print(f"[inputs] WARNING: {table} could not be read; using the saved copy from {at} ({len(df)} rows)")
        return df
    check_columns(df, need, table)
    summary["tables"][key] = {"table": table, "rows": len(df)}
    spark.createDataFrame(for_spark(df.assign(Saved_At_UTC=now))).write.format("delta") \
         .mode("overwrite").option("overwriteSchema", "true").saveAsTable(saved_table)
    return df


# ------------------------------------------------------------------ writing ----
def clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Delta-safe column names: letters, digits, underscore."""
    out = df.copy()
    out.columns = [re.sub(r"_+", "_", re.sub(r"[^0-9A-Za-z_]", "_", str(c))).strip("_") or "col" for c in out.columns]
    return out


def for_spark(df: pd.DataFrame) -> pd.DataFrame:
    """Object columns -> string (None stays None) so Spark infers one type per column."""
    out = clean_columns(df)
    for c in out.columns:
        if out[c].dtype == object:
            out[c] = out[c].map(lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))
    return out


def _write(spark, df: pd.DataFrame, table: str, run_id: str) -> int:
    """Replace this run's rows in `table` (re-runs are safe), then append."""
    if df.empty:
        return 0
    sdf = spark.createDataFrame(for_spark(df))
    if spark.catalog.tableExists(table):
        spark.sql(f"DELETE FROM {table} WHERE Run_Id = '{run_id}'")
    sdf.write.format("delta").mode("append").option("mergeSchema", "true").saveAsTable(table)
    return len(df)


def _latest(spark, table: str, run_id: str) -> None:
    spark.sql(f"CREATE OR REPLACE TABLE {table}_latest AS SELECT * FROM {table} WHERE Run_Id = '{run_id}'")


def write_outputs(spark, run_dir: Path, schema: str = OUTPUT_SCHEMA_DEFAULT,
                  shortages_csv: Path | None = None, mlflow_run_id: str | None = None) -> dict:
    """Production run folder -> Delta tables forecast_net_forecast / forecast_net_shortages (+ _latest)."""
    run_dir = Path(run_dir)
    man = json.loads((run_dir / "manifest.json").read_text())
    run_id = run_dir.name
    stamp = {"Run_Id": run_id, "Origin_YM": int(man["origin"]), "Created_At_UTC": man.get("completed_at_utc"),
             "MLflow_Run_Id": mlflow_run_id}
    done = {}
    fc = pd.read_csv(run_dir / man["forecast_file"]).assign(**stamp)
    done["forecast"] = _write(spark, fc, f"{schema}.forecast_net_forecast", run_id)
    _latest(spark, f"{schema}.forecast_net_forecast", run_id)
    if shortages_csv is not None and Path(shortages_csv).exists():
        sh = pd.read_csv(shortages_csv).assign(**stamp)
        done["shortages"] = _write(spark, sh, f"{schema}.forecast_net_shortages", run_id)
        _latest(spark, f"{schema}.forecast_net_shortages", run_id)
    return done


def write_earlier_forecasts(spark, run_dirs, schema: str = OUTPUT_SCHEMA_DEFAULT) -> dict:
    """Earlier production runs -> forecast_net_forecast only (the _latest tables are not touched).
    The dashboard compares last month's actual sales with the forecast made for it, so that run's
    forecast must be in the table even if it was made before the job wrote to Delta. Re-writing a
    run replaces its rows, so this is safe to repeat."""
    done = {}
    for run_dir in run_dirs:
        run_dir = Path(run_dir)
        man = json.loads((run_dir / "manifest.json").read_text())
        stamp = {"Run_Id": run_dir.name, "Origin_YM": int(man["origin"]),
                 "Created_At_UTC": man.get("completed_at_utc"), "MLflow_Run_Id": None}
        mlf = run_dir / "mlflow_run.json"
        if mlf.exists():
            stamp["MLflow_Run_Id"] = json.loads(mlf.read_text()).get("run_id")
        fc = pd.read_csv(run_dir / man["forecast_file"]).assign(**stamp)
        done[run_dir.name] = _write(spark, fc, f"{schema}.forecast_net_forecast", run_dir.name)
    return done


def write_scores(spark, scores: pd.DataFrame, schema: str = OUTPUT_SCHEMA_DEFAULT) -> int:
    """Accuracy of an earlier production run (rows of live_scores.csv for that run) -> forecast_net_scores.
    Run_Id = the production run that was scored, so re-scoring replaces its rows."""
    if scores is None or scores.empty:
        return 0
    n = 0
    for run_id, g in scores.groupby("run"):
        n += _write(spark, g.rename(columns={"run": "Run_Id"}), f"{schema}.forecast_net_scores", str(run_id))
    return n
