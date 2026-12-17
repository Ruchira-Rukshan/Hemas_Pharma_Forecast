# sales_forecast_input_v2 as the single training source (15 Dec 2026)

## What changed
- **v2 view** (`sql/sales_forecast_input_v2.sql`) now carries every column the model trains on, with the
  same names and meaning as the old `sales.csv`:
  - `Invoice_Qty`, `Return_Qty`: positive and negative lines of `vwsecondarysales`.
  - `Opening_WH_Unrestricted_Qty`, `Opening_WH_QC_Qty`, `Opening_WH_Blocked_Qty`: previous month's closing.
  - `Bonus_Flag` = free qty > 0.
  - `Supply_Constraint_Flag` = opening unrestricted stock ≤ 0. Left NULL when the opening snapshot is missing.
  - `First_Sale_Month`: each product's history starts at its first secondary sale, as in the old extract.
- **Checks:** two new ones in `sql/sales_forecast_input_v2_checks.sql`:
  - Check 7: are returns kept as separate lines?
  - Check 8: are the new columns consistent?
- **Forecast reader:** `Forecast_Net/feed.py` maps a v2 export to the `sales.csv` columns.
  - `load_sales` uses it automatically when the file is a v2 export (csv, parquet or xlsx).
  - Month-end stock comes from the same file, so `month_end_stock.csv` is no longer needed.
- **Distributor_Buffer_Flag:** not in v2, because the old rule is unknown. The reader sets it to 0, so the model
  ignores it. A dev check without the flag gave an average change of +0.02 points over 6 horizons (no real effect).

## How close v2 is to the old sales.csv (rows up to Oct 2026)
| Column | Rows identical |
|---|---|
| Net sales | 99.2 % (the rest is rounding) |
| Distributor stock, primary sales | 100 % |
| Inspection stock / blocked stock | 99.9 % / 98.8 % |
| Bonus flag | 99.99 % |
| Unrestricted warehouse stock | 84 % (v2 leaves out short-expiry and expired batches at the month-end date) |
| Supply constraint flag | 93.8 % (follows the stock; blank where July 2021 has no snapshot) |
| Products | 1,567 old vs 1,580 v2: 26 old products with almost no sales (47 units) are dropped, 26 new November products are added |

## Results: retrained on v2 only (preview)
| Check | Current (sales.csv + v2 stock) | v2 only |
|---|---|---|
| Dev, 12 origins, average of 6 horizons | – | +0.01 points (same) |
| Final Aug-26 (M+1) | 22.81 | **22.42** |
| Final Sep-26 (M+2) | **29.26** | 29.49 |
| Final Oct-26 (M+3) | 29.66 | **29.42** |
| November 2026 (M+1) | 27.91 | **27.80** |

**Preview caveat:**
- The current v2 export has no invoice or return columns, so the preview
  (`experiments/build_v2_preview.py`) borrows `Return_Qty` from the old sales.csv.
- Production keeps using `sales.csv` until the real columns arrive from Databricks.
- Trial runs are in `Forecast_Net/outputs_v2_trial/` (not committed). The live forecast was not changed.

## To switch production to v2
1. **Re-create the view** in Databricks from `sql/sales_forecast_input_v2.sql`.
2. **Run checks 7 and 8** from `sql/sales_forecast_input_v2_checks.sql`.
   - Check 7 must show returns near 300k for Sep and Oct 2026.
   - If it shows almost none, `vwsecondarysales` nets returns into the same line. Returns then need another source.
3. **Reset the snapshots table if needed.** If `sales_forecast_input_snapshots` already exists from an earlier job run, drop it once:
   `DROP TABLE pharma_test.frctest.sales_forecast_input_snapshots`.
   It has the old columns, and the job re-creates it with the new ones.
4. **Export** `sales_forecast_input_latest` (or the view) and set `FORECAST_SALES_PATH` to the file.
   On Databricks, point it at the exported file in the Volume.
5. **Re-check accuracy:** run `final` and `score --origin 202610 --actuals ...` and compare with the table above.
   Then run production and publish.
