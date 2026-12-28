# Running Forecast_Net on Databricks (tables only)

Every input is a Unity Catalog table or view. Every result is written to a Delta table. Runs are
logged to MLflow.

The only files are the system's own run history, kept in the Volume
`/Volumes/pharma_test/frctest/forecast_net/outputs`. Next month's run needs that history to score this month's forecast.

## How it works
```
snapshot task (SQL)     sql/job_monthly_snapshot.sql -> sales_forecast_input_latest
forecast task (notebook) databricks/run_monthly.py -> Forecast_Net/monthly_job.py:
  1. read the input tables (below) into a temporary folder on the cluster
  2. rebuild supply files from GRN / PO tables
  3. production forecast (MLflow: settings, metrics, 6 models)
  4. score every earlier forecast (last 6 months) whose months have closed since
  5. shortage list
  6. write Delta tables
```

### Inputs (change any name with the env var `FORECAST_TABLE_<KEY>`)
| Key | Table | Notes |
|---|---|---|
| SALES | `pharma_test.frctest.sales_forecast_input_latest` | monthly frozen copy of v2 |
| ITEMS | `pharma_test.frctest.forecast_item_master` | from `sql/forecast_inputs.sql` |
| GRN | `pharma_test.frctest.forecast_primary_grn` | from `sql/forecast_inputs.sql` |
| TOBEGRN | `pharma_gold.default.vwtobegrns` | existing |
| OPEN_PO | `pharma_gold.default.vwopenpurchaseorders` | existing |
| CONTRACT_PO | `pharma_test.frctest.forecast_contract_po` | view on `pharma_gold.default.vwconractandcostingpurchaseorder` (POs from Dec 2024; tested on 28 Dec 2026: same forecast and shortage list as the full history from 2019) |
| LEAD_TIME | `pharma_test.frctest.forecast_lead_time` | view on `vwitem.PlanningPeriodInMonths`, from `sql/forecast_inputs.sql` |

### Outputs, in `pharma_test.frctest`
| Table | What it holds |
|---|---|
| `forecast_net_forecast` and `_latest` | every product × M+1..M+6, with `Run_Id`, `Origin_YM`, `MLflow_Run_Id` |
| `forecast_net_shortages` and `_latest` | the shortage / exception list |
| `forecast_net_scores` | accuracy of each forecast once its months close, keyed by the scored `Run_Id` |

Re-running a month replaces that run's rows, so it never duplicates them.

## One-time setup
1. **Git folder:** clone `https://github.com/Ruchira-Rukshan/Hemas_Pharma_Forecast` into a Git folder (already done).
2. **v2 view:** re-create it from `sql/sales_forecast_input_v2.sql`. Run checks 7 and 8 in
   `sql/sales_forecast_input_v2_checks.sql`.
3. **Input objects:** run `sql/forecast_inputs.sql`. Check a (active products) should give about 800 and check b about 120,000 rows.
   No product-list table is needed: the forecast uses the active products in the sales table.
   It also creates `forecast_lead_time` and `forecast_contract_po`; check e compares the PO view with the old file.
4. **Snapshot table:** if `sales_forecast_input_snapshots` exists from an earlier run, drop it once. Then run
   `sql/job_monthly_snapshot.sql` once, which creates `sales_forecast_input_latest`.
5. **Run history folder:** in the Volume `forecast_net`, delete the test folders and create one folder `outputs`.
6. **Test the inputs:** open `databricks/run_monthly.py` (shown as `run_monthly`) on serverless compute or a **15.4 LTS ML** cluster. Its first cell installs LightGBM. Set:
   - `mode` = `inputs_only`
   - `contract_po_table` = blank (uses `forecast_contract_po`)

   Run all. It reads every table and prints the row counts. Nothing is written.
7. **First real run:** set `mode` = `monthly`, then run all. Check the new tables `forecast_net_forecast_latest`
   and `forecast_net_shortages_latest`, and the MLflow experiment `/Shared/hemas_forecast_net`.

## When SQL Server is down
The contract & costing POs now come from `pharma_gold`, so SQL Server is no longer needed. The
fallback stays in place in case the view is switched back to `sqlserver_dw` (full history). Each time the job reads
them, it saves a copy in `pharma_test.frctest.forecast_contract_po_saved`. If SQL Server cannot be
reached, the job uses the saved copy instead of failing, and the run report shows
`saved_copy_used` with the date of the copy.

The first run needs the connection, because there is no saved copy yet.

## The monthly job
The simplest way is the Jobs page: **Jobs & Pipelines → Create job**.
- **Task 1, SQL:** file `sql/job_monthly_snapshot.sql`, run on your SQL warehouse.
- **Task 2, notebook:** `databricks/run_monthly.py`, depends on task 1, with parameters `mode=monthly` and
  `contract_po_table` left blank. Use a job cluster with the 15.4 LTS ML runtime.
- **Schedule:** 07:00 on the 5th of each month, Asia/Colombo.

Or deploy `databricks.yml` with the Databricks CLI:
```
databricks bundle deploy --var warehouse_id=<id>
```
It creates the same job, paused.

### The November rule (`max_train_month`): handled by the job
`202610` keeps November 2026 test-only, as agreed, so a run in December 2026 forecasts from October.
The job lifts the rule by itself once the snapshot is two months past it: the January 2027 run
(snapshot December 2026) trains on every closed month, forecasts from December, and scores the
October forecast on November and December. The run report says which way it went (`training_cap`).
Nothing to change by hand.

## The dashboard (Databricks AI/BI)
File: `databricks/dashboards/forecast_net.lvdash.json`, built by `tools/build_dashboard.py` (change
the script, not the JSON, then re-run it). It reads the views in `sql/dashboard_views.sql`, which
always show the latest run, so the dashboard updates by itself after each monthly job.

| Page | What it shows |
|---|---|
| Overview | products forecast, next month's units, urgent shortages, last month's error, actual vs forecast trend, forecast by agency |
| Forecast | one row per product: last month's actual vs our forecast vs the sales team's forecast (`factuploadforecast`, newest saved version) with each one's error; next month's forecast and range vs the sales team's; L3M average, stock, cover; budget (`factprimarybudget`), actual vs budget, both forecasts vs budget, LKR values (distributor price from `dimdistributorprice`), annual budget and financial-year progress. Counters compare both forecasts' error on last month and show budget achievement. The actual-vs-forecast charts also draw the budget |
| Product forecast | filters for agency, product, reliability; actual vs forecast chart; forecast table with the 80% range |
| Shortages | filters for agency and priority; sales at risk by agency; the shortage list with actions |
| Accuracy | forecast error by month against the 3-month average; every score |

**Set it up once, after the first monthly run:**
1. Run `sql/dashboard_views.sql` in the SQL editor. Checks a–g should show about 800 products,
   actual months up to the last closed month, and the shortages by priority.
2. In your Git folder, open `databricks/dashboards/forecast_net.lvdash.json`. It opens as a
   dashboard draft. (Or go to **Dashboards → Create → Import dashboard from file**.)
3. Pick your SQL warehouse at the top, check the 4 pages, then click **Publish**. Leave
   "Embed credentials" on so viewers don't need access to the tables themselves.
4. **Share** it with the planning team. Optional: **Schedule** an email of the dashboard after the
   job runs (for example 09:00 on the 5th).

The bundle (`databricks bundle deploy`) also deploys the dashboard.

## Local check
`python -m experiments.local_job_check <folder>` runs the whole job on the local data, served as fake tables.
On 17 Dec 2026 it produced the same forecast as the v2 trial run, on every product. On 21 Dec 2026 a
second run scored an earlier forecast and wrote the scores table.
`python -m experiments.check_dashboard_sql <folder>/outputs` then runs the dashboard views and all 22
dashboard queries on those results (DuckDB stands in for Databricks SQL).
