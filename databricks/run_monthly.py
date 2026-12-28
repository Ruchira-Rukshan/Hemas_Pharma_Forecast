# Databricks notebook source
# MAGIC %md
# MAGIC # Forecast_Net monthly run
# MAGIC Reads every input from Unity Catalog tables, runs the production forecast (logged to MLflow),
# MAGIC scores last month's forecast, builds the shortage list, and writes the results to Delta tables:
# MAGIC `forecast_net_forecast`, `forecast_net_shortages`, `forecast_net_scores` (each with a `_latest` table).
# MAGIC
# MAGIC **Run it** on serverless compute or on a cluster with Databricks Runtime 15.4 LTS ML or newer.
# MAGIC Start with `mode = inputs_only` to check that every table can be read.

# COMMAND ----------

# MAGIC %pip install -q "lightgbm==4.7.0" "mlflow>=2.14,<4" "openpyxl>=3.1"

# COMMAND ----------

# The cell above installs what the forecast needs (serverless has no LightGBM; on an ML runtime it is
# quick). LightGBM is pinned to the version the model settings were validated with.
dbutils.library.restartPython()

# COMMAND ----------

dbutils.widgets.dropdown("mode", "inputs_only", ["inputs_only", "monthly"], "Mode")
dbutils.widgets.text("contract_po_table", "", "Contract & costing PO table (blank = forecast_contract_po)")
dbutils.widgets.text("lead_time_table", "", "Lead-time table (blank = forecast_lead_time)")
dbutils.widgets.text("output_root", "/Volumes/pharma_test/frctest/forecast_net/outputs", "Run history folder (Volume)")
dbutils.widgets.text("output_schema", "pharma_test.frctest", "Schema for result tables")
dbutils.widgets.text("max_train_month", "202610", "Training cap (lifts itself once the next month closes)")

# COMMAND ----------

import os
import sys
from pathlib import Path

repo_root = Path(os.getcwd()).parent          # this notebook lives in <repo>/databricks
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from Forecast_Net import monthly_job          # imports no settings until the environment is set

report = monthly_job.run(
    spark,
    repo_root=repo_root,
    output_root=dbutils.widgets.get("output_root"),
    output_schema=dbutils.widgets.get("output_schema"),
    contract_po_table=dbutils.widgets.get("contract_po_table").strip(),
    lead_time_table=dbutils.widgets.get("lead_time_table").strip(),
    max_train_month=dbutils.widgets.get("max_train_month").strip(),
    mode=dbutils.widgets.get("mode"),
)

# COMMAND ----------

import json
dbutils.notebook.exit(json.dumps(report, default=str))
