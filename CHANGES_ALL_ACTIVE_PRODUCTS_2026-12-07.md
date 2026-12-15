# All active products, no focus list (7 Dec 2026) - REPLACES All_Active_Scope_Update_2026-12-07.zip

Shows EVERY Active product (807 at origin 2026-10) without FocusItemCodes.xlsx or Budget.xlsx:
777 that sold in the last 12 months are forecast; 30 DORMANT ones (no sales in 12 months) are shown with
no forecast (0, labelled DORMANT) and flagged 'REVIEW' on the exception list (status / stock check). New products (under 9 months) use simple rules chosen on dev.

| Area | Files |
|---|---|
| Dormant products | `Forecast_Net/scope.py`, `run_forecast.py`, `exceptions.py`, `backend/services/active_scope.py` |
|---|---|
| Scope + age rules | `Forecast_Net/scope.py` (new), `Forecast_Net/outputs/young_intervals.json` (new), `config.py`, `data_prep.py`, `run_forecast.py`, `reliability.py`, `publish.py`, `minmax.py`, `README.md` |
| Backend / dashboard | `backend/services/active_scope.py`, `forecast_service.py`, `sku_master_service.py`, `backend/engines/forecast_orchestrator.py`, `backend/engines/insights_engine.py` |
| Tests | `tests/test_scope.py` (new, 6 tests) -> 48 tests in total |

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
Expected: production prints "Established ~700, New ~77, Dormant 30" and "807 SKUs"; publish "skus": 807;
Insights shows 807 SKUs with a second agency "UNASSIGNED" (products not in the Agency map).
