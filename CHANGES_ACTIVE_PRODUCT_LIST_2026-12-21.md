# Product list: active products instead of the fixed 728 (21 Dec 2026)

## What changed
The closed-month check and the dev / final accuracy checks used a fixed list of 728 products
(`FocusItemCodes.xlsx`). They now use the products that are **Active (Statusnumber 1)** in the sales
feed: 807 today (672 in both lists, 56 only in the old list, 135 only in the new one).

- No list to maintain; on Databricks no table is needed (the 728 hard-coded codes are gone from
  `sql/forecast_inputs.sql`, which now drops `forecast_focus_items` if it exists).
- `FORECAST_FOCUS=file` brings the fixed list back.
- `reliability.sku_signals` now skips products launched after the origin (only mattered once
  newer products joined the list).

## Results
| Check | Old list (728) | Active products (807) |
|---|---|---|
| Production forecast, origin Oct 2026 | 4,842 rows, M+1 total 4,024,582 | **identical, every row** |
| November 2026 test, M+1 WAPE | 27.91 | **27.9** |
| November 2026, 80% range coverage | 81.8% | **81.8%** |
| Dev mean AI WAPE (lgbm_a, 12 origins) | 26.42 | 25.96 |
| Dev choice of settings and blend | lgbm_a, {1:1, 2:1, 3-6:0.8} | **same** |
| Final check, Aug / Sep / Oct 2026 WAPE | 22.81 / 29.26 / 29.66 | 23.43 / 30.23 / 31.20 |

The forecast and the November test do not change, because production already forecast the active
products. Only the test figures move, since they now score a different product set: the 135 newer
products have short histories and are harder to forecast, and the 56 dropped ones are discontinued.
The new figures are the baseline from now on.

Note: choosing test products by today's status leaves out products that were discontinued later, so
the dev / final figures are measured on products that are still on sale.

Trial outputs: `Forecast_Net/outputs_active_trial/` (not committed). The frozen settings file was not changed.
