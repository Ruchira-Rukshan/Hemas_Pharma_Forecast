# Changes - min/max for C-class SKUs (2 Dec 2026)

Unzip over the project root (after the catch-up update).

| File | Change |
|---|---|
| `Forecast_Net/minmax.py` (new) | min/max levels, order suggestions, Excel output |
| `tests/test_minmax.py` (new) | 5 tests incl. "held-out month sales are never read" |
| `Forecast_Net/README.md` | section |

```
python -m unittest tests.test_minmax tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply -v   # 41 tests
python -m Forecast_Net.minmax --origin 202610
```
