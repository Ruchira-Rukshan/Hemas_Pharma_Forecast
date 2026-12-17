# Moving Forecast_Net to Databricks, with MLflow (15 Dec 2026)

> **Update 17 Dec 2026:** the Databricks path is built: inputs are read from tables, results are
> written to Delta tables, and there is a run notebook and a monthly job. Steps are in
> `DATABRICKS_SETUP.md`. Still open: the contract & costing PO table name, and the v2 re-create.


## Short answer: is it ready?
**The code is ready. The inputs are not yet.**

- **Portable code:** Forecast_Net is plain Python (pandas + LightGBM) with no Windows-only parts. Every
  input and output path can be set with an environment variable. It runs on a Databricks cluster
  unchanged.
- **MLflow:** now built in. Each run is logged automatically and logs to the Databricks workspace when run there.
- **Main input not built in Databricks:** the model trains on `data/sales.csv` from the old data warehouse.
  No Databricks table produces that file yet (blocker 1 below).
- **Other inputs are local:** a few smaller files are still local files (blocker 2).
- **Dashboard and backend:** Flask + React need a decision of their own (blocker 3).

## Blocker 1: the training table (sales.csv contract)
**Update 15 Dec 2026: mostly solved.** v2 now has all model columns, and the forecast can train on a
v2 export directly. See `CHANGES_V2_SINGLE_SOURCE_2026-12-15.md`. Still open: Databricks must
re-create the view, and check 7 must confirm that returns are separate lines in `vwsecondarysales`.
The distributor buffer flag was dropped (no effect on accuracy). The original analysis follows.

The model needs these columns (`Forecast_Net/config.py`, `REQUIRED_COLS`). The table shows where
each one can come from in `sales_forecast_input_v2`:

| sales.csv column | From v2 | Status |
|---|---|---|
| Year, MonthNo, ItemCode, Statusnumber, Net_Sales_Qty, Free_Qty, Value, Primary_Sales_Qty | same columns | ready |
| Available_Primary_Inventory_Qty (**opening** stock) | `Opening_WH_Available_Qty` | ready |
| Distributor_Inventory_Qty (**opening**) | `Opening_Distributor_Inventory_Qty` | ready |
| Bonus_Flag | `Free_Qty > 0` (matches sales.csv on 100 % of rows) | ready |
| Supply_Constraint_Flag | opening warehouse stock `<= 0` (matches 100 %) | ready |
| Invoice_Qty, Return_Qty | positive / negative lines of `vwsecondarysales` (Net = Invoice - Return on 99.5 % of rows) | SQL to add and check |
| Distributor_Buffer_Flag | **unknown rule**; best guess matches only 58 % of flagged rows | **needs a decision** |

**Options for Distributor_Buffer_Flag:**
1. Ask whoever built the old extract for its definition.
2. Run the dev check without the feature. If accuracy holds, drop it from the model.

Then add a view `sales_forecast_model_input` over v2 that outputs exactly these columns. The forecast
would read it in place of sales.csv.

## Blocker 2: other local inputs
| File | Used by | Databricks source |
|---|---|---|
| `data/Master Data/FocusItemCodes.xlsx` | focus product list (scope fallback) | upload to a Volume, or a table |
| `data/Master Data/Agency map.xlsx` | names in the exception list | `dimitem` / agency dimension |
| `data/raw_supply/*.csv` (PrimaryGRN, ToBeGRNs, OpenPurchaseOrders, ConractandCostingPurchaseOrder, LeadTime) | supply features, stock-out flags, shortage list, min-max | matching UC tables (from the earlier mapping) |
| `data/lead_time_master.csv`, `lead_times_estimated.csv` | shortage list, min-max | built by `build_supply` from the above |

**Fastest route:** put these files in a Unity Catalog Volume (for example
`/Volumes/pharma_test/frctest/forecast_net/`). Point the existing path variables at it, then replace
them with tables one at a time.

## Blocker 3: dashboard and backend
The Flask backend and React dashboard read the forecast files. They are not a scheduled job.

**Options:**
- Host them as a **Databricks App**.
- Keep them where they are and read the forecast from a Delta table.

This decision can wait until the forecast job itself runs.

## Target monthly job (Databricks Workflows, 5th of the month, 07:00)
1. **snapshot:** `sql/job_monthly_snapshot.sql`, on a SQL warehouse. Already written, with quality gates.
2. **prepare_inputs:** read `sales_forecast_model_input` and `sales_forecast_input_latest`, write
   `sales.csv` and `month_end_stock.csv` to the Volume, then run `build_supply`.
3. **forecast:** `python -m Forecast_Net.run_forecast production`. Logged to MLflow, and the six models are registered.
4. **score:** `run_forecast score --origin <previous origin>`. Logs last month's accuracy to MLflow.
5. **exceptions:** `python -m Forecast_Net.exceptions`.
6. **publish:** write the forecast and the shortage list to Delta tables for the dashboard and planners.

Package it as a Databricks Asset Bundle (`databricks.yml`) in this repo, deployed with
`databricks bundle deploy`. Then the Git repo is the single source of truth.

## MLflow (done)
`Forecast_Net/tracking.py` logs every `final`, `production` and `score` run:

- **params:**
  - model settings (including month-end stock features)
  - blend weights
  - origin and cutoff
  - sha256 of the sales and stock files
- **metrics:**
  - WAPE and bias per horizon, also MA3, active products and normal-stock months
  - 80 % range coverage
  - forecast totals and reliability counts
- **artifacts:** the whole run folder (forecast CSV, manifest, score files).
- **models:** production logs the six LightGBM horizon models (`model_M1` .. `model_M6`), each with its feature list.

| | Local | Databricks |
|---|---|---|
| Where runs go | `Forecast_Net/outputs/mlflow.db`, files in `outputs/mlartifacts/` | workspace experiment `/Shared/hemas_forecast_net` |
| How to view | `mlflow ui --backend-store-uri sqlite:///Forecast_Net/outputs/mlflow.db` | Experiments page |

**Settings:**
- `FORECAST_MLFLOW=0` turns tracking off.
- `FORECAST_MLFLOW_EXPERIMENT` sets the experiment name.
- `FORECAST_MLFLOW_REGISTER=pharma_test.frctest.hemas_forecast_net` registers the M+1 model in Unity Catalog.
- `FORECAST_MLFLOW_STRICT=1` makes a tracking failure stop the run. By default a tracking outage only warns, so it never blocks the monthly forecast.

The model is retrained every month by design. The registry therefore holds one version per month,
with its accuracy logged against it once the month closes.
