"""v2 feed -> sales.csv contract: column mapping, opening stock, first-sale trim, strictness."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from Forecast_Net.feed import NEEDED, is_v2, to_sales_contract


def _v2(n_months=4, first_sale=1):
    rows = []
    for i in range(n_months):
        sale = 10.0 * (i + 1) if i >= first_sale else 0.0
        rows.append({
            "year": 2026, "monthno": i + 1, "Time_Index": 202601 + i, "itemcode": 600001, "Statusnumber": 1,
            "Net_Sales_Qty": sale, "Free_Qty": 1.0 if i == 2 else 0.0, "value": sale * 5, "primary_sales_qty": 7.0,
            "Available_Primary_Inventory_Qty": 100.0 + i, "Distributor_Inventory_Qty": 50 + i, "totalstock": 150.0 + 2 * i,
            "Invoice_Qty": sale + 2, "Return_Qty": 2.0,
            "Opening_WH_Unrestricted_Qty": 80.0 + i, "Opening_WH_QC_Qty": 5.0, "Opening_WH_Blocked_Qty": 3.0,
            "Opening_WH_Available_Qty": 88.0 + i, "Opening_Distributor_Inventory_Qty": 40 + i,
            "Bonus_Flag": 1 if i == 2 else 0, "Supply_Constraint_Flag": None if i == 0 else 0,
            "First_Sale_Month": f"2026-{first_sale + 1:02d}-01",
        })
    return pd.DataFrame(rows)


class Contract(unittest.TestCase):
    def test_columns_and_opening_stock(self):
        d = to_sales_contract(_v2(first_sale=0))
        self.assertTrue(is_v2(_v2()))
        r = d[d.MonthNo == 2].iloc[0]
        self.assertEqual(r.Available_Primary_Inventory_Qty, 81.0)     # OPENING unrestricted, not month-end 101
        self.assertEqual(r.Total_Primary_Inventory_Qty, 89.0)
        self.assertEqual(r.Inspection_Stock_Qty, 5.0)
        self.assertEqual(r.Blocked_Stock_Qty, 3.0)
        self.assertEqual(r.Distributor_Inventory_Qty, 41)
        self.assertEqual(r.WH_End_Qty, 101.0)                          # month-end kept separately
        self.assertEqual(r.DB_End_Qty, 51)
        self.assertEqual(r.Secondary_Sales_Qty, r.Invoice_Qty)
        self.assertEqual(r.Distributor_Buffer_Flag, 0)
        self.assertTrue(np.isnan(d[d.MonthNo == 1].Supply_Constraint_Flag.iloc[0]))   # missing snapshot stays NaN

    def test_starts_at_first_sale(self):
        d = to_sales_contract(_v2(first_sale=2))
        self.assertEqual(d.MonthNo.min(), 3)
        d2 = to_sales_contract(_v2(first_sale=2).drop(columns="First_Sale_Month"))   # computed when column absent
        self.assertEqual(d2.MonthNo.min(), 3)

    def test_product_without_sales_dropped(self):
        v = _v2()
        v["Net_Sales_Qty"] = 0.0
        v["First_Sale_Month"] = None
        self.assertEqual(len(to_sales_contract(v)), 0)

    def test_old_export_without_model_columns_refused(self):
        with self.assertRaisesRegex(ValueError, "missing columns"):
            to_sales_contract(_v2().drop(columns=["Return_Qty", "Bonus_Flag"]))
        self.assertIn("Opening_WH_Unrestricted_Qty", NEEDED)

    def test_load_sales_reads_v2_file(self):
        from Forecast_Net.data_prep import load_sales
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "feed.csv"
            _v2(first_sale=0).to_csv(p, index=False)
            d = load_sales(p)
        self.assertEqual(len(d), 4)
        self.assertIn("YM", d)
        self.assertEqual(d.ItemCode.iloc[0], 600001)


if __name__ == "__main__":
    unittest.main()
