# Insights shows OUR model's forecast (4 Dec 2026)

| File | Change |
|---|---|
| `backend/engines/insights_engine.py` | "Current Forecast" = our model's forecast for the reporting month (same as Sys Forecast); new per-SKU "Next Month Forecast" from the latest published forecast. INSIGHTS_FORECAST_SOURCE=external switches back to Forecast.xlsx |
| `Dashboard/src/pages/Insights.jsx` | cards renamed "Current Forecast (Model)" and "Loss (Forecast vs Actual)"; new "Next Month Forecast" column + sort button; header month label fix |
| `backend/services/insights_service.py` | stale Forecast.xlsx sheet not used for another month (from the previous update) |
| `tools/verify_dashboard.py` | also checks current forecast = model forecast and next month = latest published forecast |

Apply: unzip over the project root, stop the backend (Ctrl+C), `cd backend` + `python app.py`,
Insights -> Run Engine, Ctrl+F5. Then `python tools/verify_dashboard.py` (second window) -> PASS.
