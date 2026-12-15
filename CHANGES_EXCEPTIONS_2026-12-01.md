# Changes - supply exception list (1 Dec 2026)

Unzip over the project root (after the reliability update).

| File | Change |
|---|---|
| `Forecast_Net/exceptions.py` (new) | stock projection, lost units, actions by lead time, Excel output |
| `tests/test_exceptions.py` (new) | 7 tests incl. "held-out month sales are never read" |
| `tools/export_forecast_excel.py` (new) | planner Excel of the latest production forecast |
| `Forecast_Net/README.md` | section |

```
python -m unittest tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply -v   # 34 tests
python -m Forecast_Net.exceptions --origin 202610
```
November sales are not used anywhere: keep them for the final test.
