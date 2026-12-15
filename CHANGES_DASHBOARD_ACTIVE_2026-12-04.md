# Changes - dashboard shows active products only (4 Dec 2026)

Unzip over the project root. Restart the backend afterwards.

| File | Change |
|---|---|
| `backend/services/active_scope.py` (new) | active SKU list from sales.csv (Statusnumber == 1); `FORECAST_ACTIVE_ONLY=0` turns it off |
| `backend/services/forecast_service.py` | focus list and budget list filtered to active SKUs |
| `backend/services/sku_master_service.py` | SKU master filtered to active SKUs |
| `tools/verify_dashboard.py` (new) | checks the running backend against sales.csv and the locked forecast |

After unzipping:
```
python -m Forecast_Net.publish
start.bat                       (or restart the backend)
Insights page -> Run Engine
python tools/verify_dashboard.py     (second Command Prompt, backend running)
```
Insights, Forecast and agency views then show 672 active SKUs.

NOT fixed (needs real data):
* Inventory and Horizon pages: data/Inventory.xlsx only has Jul-Aug 2026 (sample-like data), and
  data/ToBeGRN.xlsx is missing. Their engines cannot run for November, so they still show old results.
* All LKR values on the dashboard use data/DistributorPrice.xlsx, where every product is priced at LKR 120
  (placeholder). Do not use dashboard LKR figures until real prices are loaded.
