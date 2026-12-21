# Forecast_Net — Net_Sales_Qty forecasting

Forecasts monthly `Net_Sales_Qty` (invoices − returns) for the 728 focus SKUs, 6 months ahead,
from `data/sales.csv`. Target column is set in one place: `Forecast_Net/config.py`
(`TARGET_COL`, or the `FORECAST_TARGET_COL` environment variable).

## Workflow (run from the project root)

| Step | Command | Uses data | Purpose |
|---|---|---|---|
| 1 | `python -m Forecast_Net.run_forecast dev` | ≤ 2026-07, origins 2025-07..2026-06 | Pick model config + MA3 blend weight per horizon. Writes `outputs/selected_config.json`. |
| 2 | `python -m Forecast_Net.run_forecast final` | train ≤ 2026-07, score Aug–Oct | One honest holdout check with the frozen config. |
| 3 | `python -m Forecast_Net.run_forecast production` | all closed months | Forecast the next 6 months, 728 × 6 rows. |
| 4 | `python -m Forecast_Net.run_forecast score --origin 202610` | newly closed months | Live accuracy once e.g. November closes. Appends to `outputs/live_scores.csv`. |
| — | `python -m Forecast_Net.run_forecast compare --other <csv> --label legacy` | Aug–Oct | Score another model's July-origin forecast on the same SKU-months. |

Windows: `05_FORECAST_NET_WINDOWS.bat dev | final | production | score 202610`.

**Discipline:** tune only in `dev`. If you change the model after seeing `final` numbers, those numbers
stop being an honest holdout — `final` warns when it has already been run with the same config.

## Data handling

* **Closed months only.** The current calendar month is always excluded, and the latest remaining
  month is rejected if its volume is < 70 % of the prior 6-month median (partial extract).
* **Negative Net** (returns > invoices) is treated as 0 demand.
* **SKU 612103** has no history → explicit `COLD_START` row with 0, never an invented number.
* `Statusnumber` is today's status, not as-of → never used as a feature.
* The integer-division truncation in the old SQL is < 1 unit per value; fixed in
  `sql/sales_monthly_closed.sql`.

## Model

Global LightGBM, one direct model per horizon (M+1..M+6), L1 loss on demand ÷ 6-month mean,
weighted by that mean (≈ optimises WAPE). Features: 12 lags, 3/6/12-month means, volatility,
zero-rate, free-goods, returns, distributor/primary/warehouse stock ratios, flags, history
length, target calendar month. SKUs with < 6 months of history fall back to MA3.

Leakage guard (tested): a forecast for origin O is identical whether or not data after O exists.

## Outputs

`Forecast_Net/outputs/<mode>/<run_id>/` — never overwritten. Each run has `manifest.json`
(input SHA-256s, config, versions) and `forecast_horizon_<origin>.csv` with the same key
columns as the old pipeline (`ItemCode, Horizon, Forecast_Month, Forecast_Qty, AI_Forecast_Qty,
Origin_MA6_Qty, Used_Model, Routing_Reason, Fallback_Used, History_Months, Origin_YM,
History_Base_Month`). `outputs/production/latest.json` points to the newest production run.

## v2: diagnostics, benchmark, intervals (27 Nov 2026)

```
python -m Forecast_Net.benchmark stats            # + classes, lgbm_base, lgbm_tweedie, lgbm_joint
python -m Forecast_Net.diagnostics --freeze       # choose rules/intervals on dev, store in selected_config
python -m Forecast_Net.run_forecast final         # one-time check incl. 80% interval coverage
python tools/export_diagnostics_report.py         # Excel report
python -m Forecast_Net.run_forecast production [--status-rule]
```
* Every forecast row now has `Lower_80`, `Upper_80` (80% range), `ABC_Class`, `Demand_Pattern`.
* Intervals: split-conformal on dev residuals / max(MA6, MA12), per horizon x ABC class.
* No post-processing rule (Croston/SBA/TSB for intermittent SKUs, collapse cap) beat the
  model by >= 0.5 pts on dev, so none is applied. Tweedie loss and all-SKU training were worse.
* `--status-rule` (opt-in business rule, not backtestable): discontinued fade to 0 by M+3;
  to-be / temporarily discontinued capped at last-3-month average. Model value kept in
  `Forecast_Qty_Model`.

## Supply data (30 Nov 2026)

Put the four SAP exports in `data/raw_supply/` (keep a dated copy of each month's files), then:
```
python -m Forecast_Net.build_supply
```
| Output | Content |
|---|---|
| `data/supply_monthly.csv` | SKU x closed month: receipts (local / foreign / free), orders placed, open PO quantity as of month-end, cover, stock-out flags |
| `data/supply_pipeline_current.csv` | SKU: confirmed pending (ToBeGRNs) by due month, open contracts, stock now, cover incl. incoming |
| `data/lead_times_estimated.csv` | per-SKU PO->receipt and contract->receipt days (estimates, biased low) |

PO prefix: 46 local, 49 foreign, 45 local FREE, 47 foreign FREE (bonus stock).
Stale rules: PO lines count as incoming for 90 days (since creation / last receipt); contracts 365 days.

* Receipts reconcile with stock movement (ratio 0.98, 88 % of months within 20 %).
* `Hindsight_*` columns use the month's own receipts: for cleaning training history only, never as features.
* Free POs are almost never booked in PrimaryGRN -> `Open_PO_Qty_Free_EOM` is unreliable and excluded from the total.
* ~3/4 of recent PO quantity is closed without receipt (cancelled): as-of open quantity overstates real supply.
* Contract history cannot be rebuilt (only 27 % link to receipts) -> archive OpenPurchaseOrders.csv monthly.
* `ToBeGRNs` is the only source of promised dates and exists only for today -> archive it monthly.

## Demand forecast (1 Dec 2026)

Every forecast file now has two numbers per SKU-month:

| Column | Model | Use for |
|---|---|---|
| `Forecast_Qty` | sales model (unchanged) | sales plans / budgets: what will actually be sold |
| `Demand_Qty` | same frozen model, trained WITHOUT stock-out months | ordering / stock-out prevention: what customers would buy if stock were available |
| `Demand_minus_Sales_Qty` | difference | sales expected to be lost to supply problems |

Needs `data/supply_monthly.csv` (`python -m Forecast_Net.build_supply`); without it `Demand_Qty` is skipped.
Evidence: dev (12 origins) normal-stock WAPE 23.15 -> 22.73 (47/57 cells), recovery months 46.1 -> 38.6;
final check Aug-Oct normal-stock months 19.62/22.37/19.91 -> 19.75/20.80/18.45.
Do NOT judge or use `Demand_Qty` as a sales forecast: in stock-out months it is meant to be higher
than what was sold. Open-PO features were tested and gave no gain. `Demand_Qty` has no 80 % range yet,
and it ignores discontinuation (use `--status-rule` or planner review for phase-outs).

Production refuses a half-loaded latest month. Re-extract sales.csv after month close,
or pass `--origin YYYYMM` explicitly to forecast from an earlier closed month.

## Reliability flag + normal-stock scoring (1 Dec 2026)

Every forecast row has `Reliability` (High / Medium / Low) and `Reliability_Reasons`.

| Level | Rule (all known at the forecast date) |
|---|---|
| Low | stock-out now / in last 3 months, sales collapsed (<20 % of prior level), not active (production only), or 2+ medium reasons |
| Medium | one of: low stock cover (<0.5 month), C class, erratic/lumpy/intermittent, volatile (CV > 0.6), history < 12 months |
| High | none of the above |

Checked before adoption (fixed rules, not tuned):

| | High | Medium | Low |
|---|---|---|---|
| Dev WAPE (12 origins) | 22.4 % | 27.0 % | 50.0 % |
| Aug-Oct 2026 WAPE | 20.2 % | 27.9 % | 76.2 % |
| Share of volume | ~75 % | ~13 % | ~12 % |

Ordering High < Medium < Low held at 11 of 12 dev origins.

`score` now also reports WAPE on normal-stock months (supply failures are not forecast failures)
and WAPE by reliability level. Needs `data/supply_monthly.csv` rebuilt after each new extract.

## Supply exception list (1 Dec 2026)

```
python -m Forecast_Net.exceptions --origin 202610     # -> Forecast_Net/outputs/exceptions/*.csv + .xlsx
```
Per SKU, month by month: stock now (warehouse + QC + distributors) + receipts booked this month
+ confirmed deliveries (ToBeGRNs) - Demand_Qty. Gives first shortage month, lost units and an action:
1 Urgent/expedite (short inside the lead time) | 2 Order this month | 3 Plan ahead | 4 Watch | 5 Phase-out | 6 OK.
Open contract -> ~1 month (call-off is fast). Lead times: `data/lead_time_master.csv` if present, else
contract->receipt estimate, else 3 months. Not backtested (ToBeGRNs exists only for today); it never
reads sales of the held-out month, only its opening stock (tested).

`tools/export_forecast_excel.py` - planner Excel of the latest production forecast.

## Product list: active products, no focus file (21 Dec 2026)

The closed-month check and the dev / final scores now use the products that are Active
(`Statusnumber == 1`) in the sales feed, instead of the fixed 728 in FocusItemCodes.xlsx.
Nothing to maintain, and on Databricks no list table is needed. `FORECAST_FOCUS=file` brings the
fixed list back. Results before and after: `CHANGES_ACTIVE_PRODUCT_LIST_2026-12-21.md`.

## Scope: all active products (7 Dec 2026)

Production no longer depends on FocusItemCodes.xlsx or Budget.xlsx. It forecasts every product that is
Active (Statusnumber == 1) and sold something in the last 12 closed months (777 at origin 2026-10).
Active products with no sales in 12 months are dormant: not forecast. Optional `data/scope_overrides.csv`
(ItemCode, Action = include | exclude). `FORECAST_SCOPE=focus` switches back to the old list.
dev / final runs keep the focus list so the validated results stay reproducible.

Method by product age (months since first sale), chosen on dev (a rule had to beat "average of last 2
months" in BOTH halves of 2025-07..2026-06):

| Age | Next month | Later months |
|---|---|---|
| 1-2 months | last month | last month |
| 3-5 months | last month | average of last 2 months |
| 6-8 months | average of last 2 months | average of last 2 months |
| 9+ months | main model | main model |

Tested and rejected: launch curve, single growth factor. Adding the new products to training does not
change accuracy for the others (26.19 % vs 26.18 %). New products: own 80 % ranges
(outputs/young_intervals.json, 86 % coverage on dev; very wide for 1-2 months), Demand_Qty = Forecast_Qty,
reliability reason "new product", not included in min/max (multiplier validated on established products).
Columns `Product_Segment` (Established / New) and `Product_Age_Months` in every forecast file.

## Min / max for C-class SKUs (2 Dec 2026)

```
python -m Forecast_Net.minmax --origin 202610       # -> Forecast_Net/outputs/minmax/*.csv + .xlsx
```
Min = 1.8 x sales forecast over (lead time + 1 month, max 6); Max = Min + 1 month of forecast.
Position (stock + confirmed incoming in the window) < Min -> order up to Max; far above Max -> excess.
1.8 chosen on dev 2025-07..2026-01 (active C-class, no-stock-out windows, supply-team lead times): lowest
multiple reaching >= 90 % coverage at every origin (92.6 % overall; with estimated lead times it was 1.7).
Demand-history quantiles reached only 74-83 %.

Lead times: put the supply team's `LeadTime.csv` (code, PlanningPeriodInMonths) in `data/raw_supply/`;
`build_supply` writes `data/lead_time_master.csv`, used by the exception list and min/max.
0 = local supply within the month (84 focus SKUs, all local 46-POs) -> treated as 1 month.
Not yet checked on an untouched period; pack sizes / MOQ not applied.

## Reliability fix: month-end stock (2 Dec 2026)

"Stock-out now" now requires stock to be still short at the origin month-end (warehouse + QC =
next month's opening stock in sales.csv). A recent stock-out with stock back is a Medium reason
("recovering after stock-out"), because those SKUs score ~30 % WAPE, close to Medium.
Accepted on pre-set criteria: High < Medium < Low at 11 of 12 dev origins (same as before) and on Aug-Oct.
Dev: 21.5 / 28.0 / 51.3 % WAPE (was 22.4 / 27.0 / 50.0); Aug-Oct: 19.8 / 24.3 / 90.3 % (was 20.2 / 27.9 / 76.2).
The recovery-rule forecast change was tested on dev and rejected (best rule +1.2 pts on recovering SKUs, bar 2 pts).

## Scope: active products only (2 Dec 2026)

Decision: forecasts are reported, scored, exported and published for ACTIVE products only
(`Statusnumber == 1`, today's status). Training still uses all 728 focus SKUs, because choosing
training rows by today's status would leak the future. `FORECAST_ACTIVE_ONLY=0` switches back.

* `final` / `score`: extra line "Forecast (active SKUs)" (Aug-Oct 2026: 22.5 / 29.7 / 28.8 % WAPE)
* `exceptions`, `tools/export_forecast_excel.py`: 672 active SKUs only
* `publish`: dashboard gets 672 SKUs; others fall back to the old backend rule (3-month average)
* Caveat: judging only on SKUs that are active today flatters accuracy slightly (SKUs that failed
  and were discontinued are excluded). Honest read: ~0.1-0.7 points.

## Dashboard

After every `production` run, publish it so all dashboard pages use it:

```
python -m Forecast_Net.run_forecast production
python -m Forecast_Net.publish            # or Admin page -> "Publish Net Sales Forecast"
```
Publish (backend `publish_forecast_net_now`, route `POST /api/forecast/publish_net`):
* builds `data/legacy_history_latest.csv.gz` (Net Sales, stamped) — every backend raw-history
  loader now prefers this file over `fact_monthly_closed`
* rebuilds `backend/data/processed/processed_data_actual*.csv` (old copy kept in
  `_backup_before_net_sales/`), so actual-sales charts show Net Sales
* writes `forecast_latest.csv` (M+1) and `forecast_horizon_latest.csv` (M+1..M+6)
* adds the last 6 months of genuine out-of-sample M+1 forecasts (cached) so charts show
  past forecast vs actual; only `FORECAST_NET` rows are drawn as past forecasts
* rebuilds trend / combined / master-mapped files with the existing backend code
* is idempotent: publishing the same run twice adds nothing to the history

The old `/export` and `/export_horizon` endpoints are blocked (HTTP 409) because they would
overwrite the Net forecast with the retired models. `ALLOW_LEGACY_EXPORT=1` re-enables them.

## Legacy pipeline (XGBoost / CatBoost / GRU)

The old code uses `Secondary_Sales_Qty` as its internal sales-column name. It now only accepts a
prepared file where that column is filled from `TARGET_COL` and stamped with `Target_Source_Col`;
raw `sales.csv` (where `Secondary_Sales_Qty` = `Invoice_Qty`) is refused.

```
python -m Forecast_Net.data_prep --cutoff 202607             # -> data/legacy_history_202607.csv.gz
03_TRAIN_WINDOWS_GPU.bat 202607                               # retrain legacy on Net, July cutoff
```
To compare: copy the trained models into `backend/models`, run
`python backend/scripts/run_monthly_cycle.py --origin 202607 --fact data/legacy_history_202607.csv.gz`,
then `run_forecast compare --other <that forecast_horizon_202607.csv>`.

## MLflow tracking
Every `final`, `production` and `score` run is logged to MLflow automatically (`Forecast_Net/tracking.py`).

- **What's logged:** settings, data hashes, error metrics, the run folder, and the six production models.
- **Locally:** runs go to `Forecast_Net/outputs/mlflow.db`. View them with:
  `mlflow ui --backend-store-uri sqlite:///Forecast_Net/outputs/mlflow.db`
- **On Databricks:** runs go to the workspace experiment `/Shared/hemas_forecast_net`.
- **Turn it off:** set `FORECAST_MLFLOW=0`.

All settings are explained in `DATABRICKS_MIGRATION_PLAN.md`.
