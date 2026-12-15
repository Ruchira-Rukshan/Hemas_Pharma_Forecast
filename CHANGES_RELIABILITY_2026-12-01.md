# Changes - reliability flag + normal-stock scoring (1 Dec 2026)

Unzip over the project root (after the demand update).

| File | Change |
|---|---|
| `Forecast_Net/reliability.py` (new) | High / Medium / Low flag with reasons |
| `Forecast_Net/run_forecast.py` | flag in final + production; final prints WAPE by flag; score adds normal-stock and by-flag WAPE |
| `backend/engines/forecast_orchestrator.py` | publishes `Reliability`, `Reliability_Reasons` |
| `tests/test_forecast_net.py` | +2 tests (flag uses no data after origin; cold start / not active -> Low) |
| `Forecast_Net/README.md` | section + validation table |

```
python -m unittest tests.test_forecast_net tests.test_contract tests.test_supply -v   # 27 tests
python -m Forecast_Net.run_forecast production --origin 202610
python -m Forecast_Net.publish
```
