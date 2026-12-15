# Changes - supply-team lead times (2 Dec 2026)

Unzip over the project root (after the min/max update), then copy `LeadTime.csv` into `data/raw_supply/`.

| File | Change |
|---|---|
| `Forecast_Net/build_supply.py` | reads `data/raw_supply/LeadTime.csv` -> `data/lead_time_master.csv` (validated) |
| `Forecast_Net/minmax.py` | multiplier 1.8 (re-chosen on dev with the real lead times) |
| `tests/test_supply.py`, `tests/test_minmax.py` | lead-time file test; tests follow the multiplier |
| `Forecast_Net/README.md` | sections updated |

```
python -m Forecast_Net.build_supply
python -m unittest tests.test_minmax tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply -v   # 42 tests
python -m Forecast_Net.exceptions --origin 202610
python -m Forecast_Net.minmax --origin 202610
```
