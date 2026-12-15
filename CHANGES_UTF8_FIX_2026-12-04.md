# Fix - dashboard Insights engine crashed on Windows (4 Dec 2026)

Cause: log messages contain characters (an arrow, dashes) that a Windows cp1252 console cannot print.
The Insights engine crashed while reading the budget (-> "0 budgeted items") and other steps could fail.

Fix: all output is forced to UTF-8 (backend, Forecast_Net commands, check scripts, start.bat).

| File | Change |
|---|---|
| `backend/app.py` | UTF-8 stdout / stderr |
| `Forecast_Net/__init__.py` | same, for every `python -m Forecast_Net...` command |
| `start.bat` | backend window starts with PYTHONIOENCODING=utf-8 |
| `tools/verify_dashboard.py` | UTF-8; prints the server's error text instead of just "HTTP 500" |
| `tools/diagnose_backend.py` | UTF-8; collects facts for debugging |

Unzip over the project root, close BOTH dashboard windows, then:
```
start.bat
Insights page -> Run Engine   (should say 672 budgeted items)
python tools/verify_dashboard.py
```
