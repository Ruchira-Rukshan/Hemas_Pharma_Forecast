# Changes - demand forecast + supply tests (1 Dec 2026)

Unzip over the project root (after the 30 Nov supply update). Includes the updated
`Forecast_Net/outputs/selected_config.json` (adds the frozen `demand_model`) and the dev
benchmark results. Your production/final runs are not touched.

| File | Change |
|---|---|
| `Forecast_Net/model.py` | `add_supply_features`; options `clean_stockout_targets`, `extra_features` (off by default) |
| `Forecast_Net/run_forecast.py` | `Demand_Qty` in final + production; final prints demand vs sales scores; `--origin` bypasses the partial-month block |
| `Forecast_Net/data_prep.py` | partial latest month blocks production only; analysis skips it with a warning |
| `Forecast_Net/benchmark.py` | variants lgbm_clean / lgbm_po / lgbm_clean_po / lgbm_no_wh / lgbm_no_stock |
| `Forecast_Net/build_supply.py`, `tools/export_july_report.py` | use the lenient partial-month check |
| `backend/engines/forecast_orchestrator.py` | publishes `Demand_Qty`, `Demand_minus_Sales_Qty` |
| `tests/test_forecast_net.py` | +2 demand tests (no future supply info; equals sales model without stock-outs) |

```
python -m unittest tests.test_forecast_net tests.test_contract tests.test_supply -v   # 25 tests
python -m Forecast_Net.run_forecast production --origin 202610      # until sales.csv is re-extracted
python -m Forecast_Net.publish
```
