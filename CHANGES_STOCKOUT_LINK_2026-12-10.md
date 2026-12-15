# Forecast <-> stock-out system link (10 Dec 2026)

```
Forecast system --forecast_horizon_latest.csv--> Stock-out system
      ^                                                 |
      +---- stockout_flags_monthly.csv (closed months) -+
```

| File | Change |
|---|---|
| `Forecast_Net/stockout_link.py` (new) | Contract for both files: column checks, stale-origin guard, flag loading; `python -m Forecast_Net.stockout_link check` |
| `Forecast_Net/run_forecast.py` | `production` and `score` read `data/stockout_flags_monthly.csv` when present (demand-model cleaning, reliability, normal-stock scoring); manifest records `stockout_flags` (source, row counts, SHA-256). `dev` / `final` keep the cover rule so validated results reproduce |
| `backend/engines/horizon_inventory_engine.py` | Stock projection uses `Demand_Qty` (falls back to `Forecast_Qty` on old files); output adds `Demand_Qty`, `Projection_Basis`, `Lower_80`, `Upper_80`, `Reliability`. `Forecast_Qty` still = sales forecast |
| `backend/services/horizon_service.py` | Horizon risk run refuses a forecast that fails the contract (`STOCKOUT_CONTRACT=off` skips the check); response includes `forecast_contract`, `projection_basis` |
| `tests/test_stockout_link.py` (new) | 16 tests incl. "flags after the origin do not change the forecast" -> 64 tests in total |

## stockout_flags_monthly.csv (written by the stock-out system, in `data/`)
| Column | Required | Meaning |
|---|---|---|
| `ItemCode` | yes | SKU |
| `YM` | yes | closed month, YYYYMM; rows for months not yet ended are dropped with a warning |
| `StockOut_Flag` | yes | 1 = out of stock that month, 0 = not |
| `Days_Out_Of_Stock`, `Cover_Months`, `Source`, `Flag_Version` | no | kept for audit |

Where the file has no row for a SKU-month the forecast uses its own cover rule (cover < 0.25 months).
No file = exactly the previous behaviour. `STOCKOUT_FLAGS=off` ignores the file; `STOCKOUT_FLAGS_PATH` points elsewhere.

## forecast_horizon_latest.csv (read by the stock-out system)
Required: `ItemCode, Horizon, Forecast_Month, Demand_Qty, Forecast_Qty, Lower_80, Upper_80, Reliability, Run_ID, History_Base_Month`.
Refused if a column is missing, runs/origins are mixed, `Demand_Qty` is missing/negative, or the origin is more
than 1 month (`STOCKOUT_MAX_ORIGIN_LAG`) behind the last closed calendar month. Today's file (origin 2026-10) is
accepted with a warning until December closes; re-extract sales.csv for November before then.

## Verified
* 64 tests pass.
* Production at origin 2026-10 with a flags file identical to the cover rule reproduces the committed run exactly
  (Forecast_Qty, Demand_Qty, 80 % range, reliability: zero difference).
* Backend projection on the published forecast: basis `Demand_Qty`; 481 SKUs short within 6 months vs 458 with the
  sales forecast. Absolute numbers are not meaningful yet: the stock snapshot is still August 2026 and ToBeGRN.xlsx is missing.

```
python -m unittest tests.test_stockout_link tests.test_scope tests.test_minmax tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply
python -m Forecast_Net.stockout_link check
```
