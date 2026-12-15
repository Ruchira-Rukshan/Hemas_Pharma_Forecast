# Catch-up update (2 Dec 2026) - replaces ActiveOnly + ReliabilityFix updates

Unzip over the project root after `Exceptions_Update_2026-12-01`. Contains:

* Active products only for scoring, Excel exports, exception list and dashboard publish (training unchanged)
* Reliability flag judged on month-end stock; "recovering after stock-out" = Medium
* Exception list reads ToBeGRNs / PrimaryGRN columns as numbers (fixes wrong next-delivery lookups
  when ItemCode is stored as text)

Check after running production: reliability shows High 204 / Medium 189 / Low 335 (approx.),
publish shows "skus": 672, exception list has no priority 5.
```
python -m unittest tests.test_exceptions tests.test_forecast_net tests.test_contract tests.test_supply -v   # 36 tests
python -m Forecast_Net.run_forecast production --origin 202610
python -m Forecast_Net.publish
python -m Forecast_Net.exceptions --origin 202610
```
