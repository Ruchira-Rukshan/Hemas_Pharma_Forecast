# All active products, no focus list (7 Dec 2026)

Forecasts every Active product that sold in the last 12 months (777 at origin 2026-10), without
FocusItemCodes.xlsx or Budget.xlsx. New products (under 9 months) use simple rules chosen on dev.

| Area | Files |
|---|---|
| Scope + age rules | `Forecast_Net/scope.py` (new), `Forecast_Net/outputs/young_intervals.json` (new), `config.py`, `data_prep.py`, `run_forecast.py`, `reliability.py`, `publish.py`, `minmax.py`, `README.md` |
| Backend / dashboard | `backend/services/active_scope.py`, `forecast_service.py`, `sku_master_service.py`, `backend/engines/forecast_orchestrator.py`, `backend/engines/insights_engine.py` |
| Tests | `tests/test_scope.py` (new, 5 tests) -> 47 tests in total |

Run, from the project folder (stop the backend first):
```
python -m unittest tests.test_scope tests.test_minmax tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply
python -m Forecast_Net.run_forecast production --origin 202610
python -m Forecast_Net.publish
python -m Forecast_Net.exceptions --origin 202610
python -m Forecast_Net.minmax --origin 202610
cd backend && python app.py        (then Insights -> Run Engine, Ctrl+F5)
python tools/verify_dashboard.py   (second window)  -> PASS
```
Expected: production prints "scope: ~777 products ... Established ~700, New ~77"; publish "skus": ~777;
Insights shows ~777 SKUs with a second agency "UNASSIGNED" (new products not in the Agency map).
