# Dashboard Horizon page on live stock (10 Dec 2026)

The Horizon (6-month stock-out) page used `Inventory.xlsx` (July-August 2026 only) and a missing
`data/ToBeGRN.xlsx`, so it showed August stock. It now uses the same inputs as the supply exception list.

| File | Change |
|---|---|
| `Forecast_Net/live_stock.py` (new) | Opening stock (sales.csv opening-stock columns of the first forecast month: warehouse + QC, distributor) and deliveries (receipts booked in the first month from PrimaryGRN.csv + confirmed ToBeGRNs.csv lines by due month) |
| `Forecast_Net/exceptions.py` | uses `live_stock` (output verified identical to before the change) |
| `backend/services/horizon_service.py` | Horizon run uses live stock + deliveries by default; response includes `stock_inputs`. `HORIZON_STOCK_SOURCE=inventory_xlsx` restores the old source |
| `tests/test_stockout_link.py` | +1 test: Horizon page and exception list give the same end stock and lost units -> 71 tests |

## Result (forecast origin 2026-10, opening stock Nov 2026, deliveries snapshot 30 Nov)
Horizon and exception list agree on all 4,842 product-months (within 0.5 units of rounding).

| Month | Products short | Unmet demand (units) |
|---|---|---|
| 2026-11 | 86 | 369,178 |
| 2026-12 | 136 | 713,772 |
| 2027-01 | 174 | 974,387 |
| 2027-02 | 213 | 1,253,782 |
| 2027-03 | 284 | 1,836,017 |
| 2027-04 | 356 | 2,476,595 |

Later months grow because only deliveries already confirmed are counted (no future orders assumed).

## Still not live
* Inventory page (M+1 expiry buckets) still needs `Inventory.xlsx`: expiry dates exist nowhere else.
* LKR values: `DistributorPrice.xlsx` is still LKR 120 for every product.
* Deliveries snapshot is 30 Nov: drop fresh `ToBeGRNs.csv` / `PrimaryGRN.csv` into `data/raw_supply/` and re-run.

Apply: restart the backend, Horizon page -> Run Engine.
