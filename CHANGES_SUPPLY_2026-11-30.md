# Changes - supply data builder (30 Nov 2026)

Unzip over the project root. Then create `data/raw_supply/` and copy in PrimaryGRN.csv,
ConractandCostingPurchaseOrder.csv, ToBeGRNs.csv, OpenPurchaseOrders.csv (not included).

| File | Change |
|---|---|
| `Forecast_Net/build_supply.py` (new) | builds supply_monthly / supply_pipeline_current / lead_times_estimated |
| `tests/test_supply.py` (new) | stale rules, PO types, stock-out flag, no-future-information, receipts vs stock (7 tests) |
| `data/supply_monthly.csv`, `supply_pipeline_current.csv`, `lead_times_estimated.csv` (+ .json) | outputs built from your 30 Nov exports (regenerate with the command) |
| `Forecast_Net/README.md` | supply section |

```
python -m Forecast_Net.build_supply
python -m unittest tests.test_supply tests.test_forecast_net tests.test_contract -v     # 23 tests
```
The forecast model does not read these files yet; nothing about forecast results changes.
