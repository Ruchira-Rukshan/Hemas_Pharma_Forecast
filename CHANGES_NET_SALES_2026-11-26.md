# Changes — switch to Net_Sales_Qty on corrected sales.csv (26 Nov 2026)

Unzip over the project root. Existing models, artifacts, V3 files and data are not touched.

## New
| File | Purpose |
|---|---|
| `Forecast_Net/` (config, data_prep, model, run_forecast, README) | Net_Sales_Qty forecaster: `dev`, `final`, `production`, `score`, `compare` modes |
| `Forecast_Net/outputs/` | Results of the runs below (selected config, final check, production forecast) |
| `05_FORECAST_NET_WINDOWS.bat` | `dev` / `final` / `production` / `score 202610` |
| `sql/sales_monthly_closed.sql` | Fixed extract: closed months only, decimal division, no Secondary_Sales_Qty |
| `tests/test_forecast_net.py` | Leakage, closed-month guard, 728x6 output, legacy stamp (8 tests) |

## Modified
| File | Change |
|---|---|
| `Forecast_Model/train_local.py` | `FORECAST_CUTOFF` / `FORECAST_TARGET_COL` env; refuses unstamped input |
| `Forecast_Model/run_training_local.py` | `--cutoff`, `--target`; builds prepared file from sales.csv |
| `tools/data_contract.py` | cutoff/target parameters; requires `Target_Source_Col` stamp; min rows 30k |
| `tests/test_contract.py` | 3 new tests (unstamped, wrong target, October cutoff) |
| `backend/scripts/run_monthly_cycle.py` | default input `data/legacy_history_latest.csv.gz`; refuses unstamped input |
| `02_/03_/03B_*.bat` | optional cutoff argument, default 202607 |
| `requirements_local.txt`, `.gitignore` | lightgbm; ignore regenerable prepared files |

## Results (Net_Sales_Qty, 727 SKUs with actuals, WAPE)
| Month | Forecast_Net | Old legacy model | MA3 | MA6 |
|---|---|---|---|---|
| Aug 2026 (M+1) | **22.7%** | 31.9% | 26.5% | 27.1% |
| Sep 2026 (M+2) | **30.3%** | 39.6% | 34.5% | 35.0% |
| Oct 2026 (M+3) | **30.0%** | 34.3% | 31.8% | 31.8% |

Dev (origins 2025-07..2026-06, never saw Aug–Oct): mean M+1 WAPE 23.2% vs MA3 26.6%.
Production: origin 2026-10, Nov 2026 – Apr 2027, 728 x 6 = 4,368 rows.

## Verify after unzipping
```
python -m unittest tests.test_forecast_net tests.test_contract -v     # 15 tests
python -m Forecast_Net.run_forecast production                        # should reproduce the forecast
```
