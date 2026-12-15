# Month-end stock features added to the production forecast (15 Dec 2026)

## What changed
The forecast for **M+1 and M+2** now also uses the month-end warehouse and distributor stock
of the origin month, taken from Databricks `sales_forecast_input`. M+3 to M+6 are unchanged,
identical to the old model on every product.

New features:
- `wh_end_r`: warehouse stock at the end of the origin month, divided by the product's sales scale.
- `db_end_r`: the same for distributor stock.
- `stock_end_cover`: (warehouse + distributor) stock divided by the last-3-month average, capped at 24 months.

**Why only M+1 and M+2:** the dev check showed a gain at M+1 and M+2. From M+3 onward there
was none, and M+6 was slightly worse.

## Results
| Check | Old | New |
|---|---|---|
| Dev check M+1 (12 origins, Jul-25..Jun-26) | 23.32 | **22.99** (8/12 origins better) |
| Dev check M+2 | 25.55 | **25.47** (8/11 better) |
| Final check Aug-26 (M+1) | 22.62 | 22.64 |
| Final check Sep-26 (M+2) | 30.26 | **28.87** |
| Final check Oct-26 (M+3) | 29.66 | 29.66 (unchanged by design) |
| November 2026, 807 products (M+1) | 27.77 | **27.64** |
| November 80 % range coverage | 81.2 % | 82.2 % |

**Honesty notes:**
- The Aug–Oct final check and November had both already been looked at in the feature
  experiments (EXPERIMENTS_DW_FEATURES_2026-12-15.md) before this change was chosen. They are
  confirmations, not clean hold-outs.
- **December 2026 will be the first untouched test.** Score it with:
  `python -m Forecast_Net.run_forecast score --origin 202610`

## Files
- `Forecast_Net/month_end_stock.py` (new). Builds `data/month_end_stock.csv` from a sales_forecast_input export and stamps it.
- `Forecast_Net/config.py`:
  - `MONTH_END_STOCK_PATH`, `MONTH_END_FEATURES`, `MIN_MONTH_END_COVERAGE` (0.80).
  - Dev candidates now carry `extra_features` and `extra_features_max_h=2`.
- `Forecast_Net/data_prep.py`:
  - `prepare_history` merges month-end stock for months up to the cutoff only.
  - The run manifest records the file hash and coverage.
- `Forecast_Net/model.py`:
  - `build_features` computes the three features.
  - `forecast_origin` supports `extra_features_max_h`.
  - `check_month_end_inputs` stops a run when month-end stock is missing, or covers under 80 % of products for the origin month.
- `Forecast_Net/outputs/selected_config.json`:
  - `config.extra_features` and `config.extra_features_max_h` set.
  - A new `month_end_stock_model` block records the dev result. Blend weights are re-chosen but unchanged.
  - Backup: `outputs/selected_config_before_month_end_2026-12-15.json`.
- `tests/test_month_end_stock.py` (new, 15 tests): no look-ahead, no November leak, missing or stale file stops the run, M+3+ identical, strict feed reader. The full suite has 86 tests, all passing.
- `experiments/` (new): feature experiments and the dev A/B check (`dev_ab_month_end.py`).

## Runs
- **Final check:** `final_202607_20261215T073219_a0e471`
- **Production:** `production_202610_20261215T073311_bc7dcd`, now `production/latest.json`.
  - The previous pointer is saved as `production/latest_before_month_end_2026-12-15.json`.
- **Published** to the dashboard (`python -m Forecast_Net.publish`).
- **Exception list rebuilt:** `exceptions/supply_exceptions_202610_20261130.*`

## Monthly routine (new step)
Before `run_forecast production`, refresh the month-end stock from Databricks:

```
python -m Forecast_Net.month_end_stock --source <export of pharma_test.frctest.sales_forecast_input_latest>
```

If you forget, production stops with a clear message instead of forecasting on stale stock.

## Update: stock source switched to sales_forecast_input_v2 (15 Dec 2026, later the same day)
`data/month_end_stock.csv` is now built from the v2 view (`data/dw_exports/sales_forecast_input_v2.csv`).
v1 file kept as `data/month_end_stock_v1_2026-12-15.csv`.

**v2 vs v1 feed check:**
- Sales, free qty, value, primary sales and distributor stock: identical on all 116,226 shared rows.
- Warehouse stock: identical on 96.5 % of rows; v2 is 0.1–1 % lower per month. v2 checks expiry
  against the month-end stock date instead of the month start, and now counts no-expiry batches.
  Rebuilding v2 from raw SAP stock gives the same totals in every month.
- v2 drops 1,570 products with no sales or stock ever; those rows were all zero. Coverage of
  forecast products is 100 % with both files.

**Forecast results (WAPE %):**

| Check | No stock | v1 stock | v2 stock |
|---|---|---|---|
| Dev M+1 (12 origins) | 23.32 | 22.99 (8/12 better) | **22.95** (10/12 better) |
| Dev M+2 | 25.55 | 25.47 | **25.38** |
| Final Aug-26 (M+1) | 22.62 | 22.64 | 22.81 |
| Final Sep-26 (M+2) | 30.26 | 28.87 | 29.26 |
| November 2026 (M+1) | 27.77 | **27.64** | 27.91 |

**Result:** mixed. v2 is best on the 12-month dev check and worst on the three single months. All
differences are under 0.4 points. v2 is kept because it is the feed the monthly Databricks job
produces, so training and monthly inputs stay on one definition. December 2026 decides it. To go back
to v1 stock, copy `data/month_end_stock_v1_2026-12-15.csv` (and its `.json`) over
`data/month_end_stock.csv` and re-run production.

**Runs:**
- Final check: `final_202607_20261215T095949_beb44f`
- Production: `production_202610_20261215T100107_92e592` (published). The v1-stock pointer is saved as
  `production/latest_month_end_v1_2026-12-15.json`.

**Monthly routine** now uses the v2 snapshot table:
`python -m Forecast_Net.month_end_stock --source <export of pharma_test.frctest.sales_forecast_input_latest>`
