# Changes — dashboard connected to Forecast_Net (26 Nov 2026)

Unzip over the project root (same as the previous update). Does NOT touch
`Forecast_Net/outputs/` — your own production run stays the official one.

| File | Change |
|---|---|
| `Forecast_Net/publish.py` (new) | `python -m Forecast_Net.publish` — publishes latest committed production run; backfills past M+1 forecasts (cached) |
| `backend/engines/forecast_orchestrator.py` | new `publish_forecast_net_now()`; past-forecast line shows only `FORECAST_NET` rows; `forecast_origin` no longer hardcoded to 2026-07-31 |
| `backend/services/forecast_service.py` | raw history prefers `data/legacy_history_latest.csv.gz` (Net Sales) over `fact_monthly_closed` |
| `backend/routes/forecast_route.py` | new `POST /api/forecast/publish_net`; old `/export`, `/export_horizon` return 409 unless `ALLOW_LEGACY_EXPORT=1` |
| `Dashboard/src/pages/Admin.jsx` | "Publish Net Sales Forecast" button replaces the old-model export buttons |
| `Forecast_Net/README.md`, `.gitignore` | dashboard section |

First-time backup made automatically by publish:
`backend/data/processed/_backup_before_net_sales/processed_data_actual_authoritative_65m.csv`

Verified (Flask test client): forecast, agency, horizon, insights and risk endpoints return 200;
SKU chart actuals = Net_Sales_Qty; next 6 months from Forecast_Net; 6 past M+1 forecasts shown;
re-publishing adds no duplicate history; Admin.jsx compiles.
