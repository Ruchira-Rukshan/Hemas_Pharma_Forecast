# November 2026 = test month only (10 Dec 2026)

November sales arrived early as `November_2026_Sales_All_Columns.xlsx` (complete: 4.40 M net units,
107 % of the prior 6-month median). Decision: use it to TEST the locked October forecast, never to train.

| File | Change |
|---|---|
| `Forecast_Net/config.py` | `MAX_TRAIN_MONTH = 202610` (`FORECAST_MAX_MONTH`): no later month is used for training, tuning, features, supply data or the dashboard scope, even after sales.csv is re-extracted with November. Raise it to roll forward |
| `Forecast_Net/data_prep.py` | `detect_last_closed(cap=True)` applies the cap (scoring passes `cap=False`); new `load_test_actuals()` |
| `Forecast_Net/run_forecast.py` | `score --actuals <file>`: scores a committed run against an early-delivered month; adds by-segment WAPE and 80 % range coverage; `live_scores.csv` gets `Actuals_Source` |
| `Forecast_Net/model.py` | fix: AI_only / MA3 / MA6 scores were blank when new products had no value; now scored on the products that have one (dev/final numbers unchanged) |
| `data/test_actuals/November_2026_Sales_All_Columns.xlsx` | the test file (sales.csv is NOT changed) |
| `tests/test_holdout.py` (new) | 6 tests incl. "a fully re-extracted November still never reaches training" -> 70 tests |

Supply exports received on 10 Dec (ToBeGRNs, PrimaryGRN, ContractandCosting, LeadTime) are byte-identical to the
30 Nov files already in `data/raw_supply/`; nothing to rebuild.

## November result (locked run production_202610_..._9679cb, M+1, made on 8 Dec without November)
| | SKUs | WAPE | Bias |
|---|---|---|---|
| **Forecast_Net** | 807 | **27.8 %** | -4.5 % |
| Model, established products | 700 | 27.1 % | -4.7 % |
| MA3 | 777 | 31.5 % | -1.7 % |
| MA6 | 777 | 34.1 % | -1.2 % |
| Normal-stock months, sales forecast | 666 | 25.2 % | -7.8 % |
| Normal-stock months, demand forecast | 666 | 24.0 % | -4.6 % |
| High / Medium / Low reliability | 209 / 201 / 397 | 21.9 / 21.7 / 45.0 % | |
| New products | 77 | 33.2 % | -1.9 % |

80 % range covered 81.2 % of SKUs (well calibrated). Weaker than Aug 2026 M+1 (22.7 %) but still beats MA3 by ~4 pts.
November was a strong month, so the model under-forecast slightly. High and Medium reliability did not separate this month.

```
python -m Forecast_Net.run_forecast score --origin 202610 --actuals data/test_actuals/November_2026_Sales_All_Columns.xlsx
python -m unittest tests.test_holdout tests.test_stockout_link tests.test_scope tests.test_minmax tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply
```
