# Insights page fixes (4 Dec 2026)

| File | Change |
|---|---|
| `Dashboard/src/pages/Insights.jsx` | header said "Closed Reporting Actuals: July 2026 (Oct 2026)" (hard-coded "July 2026"); now shows the real month only |
| `backend/services/insights_service.py` | no longer shows a forecast sheet from another month as this month's external forecast. October used the July sheet, so "Sales forecast" and "Sales accuracy" compared a July forecast with October actuals. Now left empty until Forecast.xlsx has a sheet for the month (ALLOW_STALE_EXTERNAL_FORECAST=1 restores the old behaviour) |

Unzip over the project root, restart the backend (python app.py), Insights -> Run Engine, refresh.
Effect: the "Current forecast (sales)" card and "Sales accuracy" show no value until Forecast.xlsx has the month.
Our model's forecast and accuracy (Forecast Analysis tab) are unchanged.
