"""python -m unittest tests.test_supply -v   (needs data/raw_supply/*.csv for the data tests)"""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import build_supply as B          # noqa: E402


def mini(po_created, po_qty=100, grn=None, prefix=4900000001, item=1):
    """One SKU, months 2026-01..2026-06, one PO line, optional receipts [(date, qty)]."""
    sales = pd.DataFrame({"ItemCode": item, "Year": 2026, "MonthNo": range(1, 7),
                          "Time_Index": [202601 + i for i in range(6)], "Net_Sales_Qty": 100.0,
                          "Available_Primary_Inventory_Qty": 500.0, "Inspection_Stock_Qty": 0.0,
                          "Total_Primary_Inventory_Qty": 500.0})
    cc = pd.DataFrame({"PONumber": [prefix], "ItemCode": [item], "POQuantity": [po_qty],
                       "POCreateDate": [pd.Timestamp(po_created)]})
    g = pd.DataFrame(grn or [], columns=["DocDate", "Qty"])
    gr = pd.DataFrame({"ItemCode": item, "PurchaseOrderNumber": prefix, "DocDate": pd.to_datetime(g.DocDate),
                       "Qty": g.Qty}) if len(g) else pd.DataFrame(
        columns=["ItemCode", "PurchaseOrderNumber", "DocDate", "Qty"]).astype(
        {"ItemCode": int, "PurchaseOrderNumber": "int64", "DocDate": "datetime64[ns]", "Qty": float})
    return sales, gr, cc


def row(df, m):
    return df[df.Time_Index == m].iloc[0]


class Rules(unittest.TestCase):
    def test_fresh_po_is_open_then_goes_stale_after_90_days(self):
        s, gr, cc = mini("2026-01-20")
        r = B.build_supply_monthly(s, gr, cc, 202606)
        self.assertEqual(row(r, 202601).Open_PO_Qty_EOM, 100)       # 11 days old
        self.assertEqual(row(r, 202603).Open_PO_Qty_EOM, 100)       # 70 days old (20 Jan -> 31 Mar)
        self.assertEqual(row(r, 202604).Open_PO_Qty_EOM, 0)         # 100 days old -> stale
        self.assertEqual(row(r, 202601).Ordered_Qty, 100)

    def test_partial_receipt_reduces_open_and_resets_clock(self):
        s, gr, cc = mini("2026-01-10", grn=[("2026-02-10", 40)])
        r = B.build_supply_monthly(s, gr, cc, 202606)
        self.assertEqual(row(r, 202601).Open_PO_Qty_EOM, 100)
        self.assertEqual(row(r, 202602).Open_PO_Qty_EOM, 60)
        self.assertEqual(row(r, 202602).Receipt_Qty, 40)
        self.assertEqual(row(r, 202604).Open_PO_Qty_EOM, 60)        # 79 days since last receipt (10 Feb -> 30 Apr)
        self.assertEqual(row(r, 202605).Open_PO_Qty_EOM, 0)         # 110 days -> stale

    def test_po_type_mapping_and_free_excluded_from_open_total(self):
        for prefix, col in [(4600000001, "Local"), (4900000001, "Foreign"), (4500000001, "Free"), (4700000001, "Free")]:
            s, gr, cc = mini("2026-01-10", grn=[("2026-01-15", 30)], prefix=prefix)
            r = B.build_supply_monthly(s, gr, cc, 202606)
            self.assertEqual(row(r, 202601)[f"Receipt_Qty_{col}"], 30, prefix)
            open_total = row(r, 202601).Open_PO_Qty_EOM
            self.assertEqual(open_total, 0 if col == "Free" else 70, prefix)
            self.assertEqual(row(r, 202601)[f"Open_PO_Qty_{col}_EOM"], 70, prefix)

    def test_stockout_flag_uses_receipts(self):
        s, gr, cc = mini("2026-01-10", grn=[("2026-05-05", 400)])
        s["Available_Primary_Inventory_Qty"] = 5.0
        s["Total_Primary_Inventory_Qty"] = 5.0
        r = B.build_supply_monthly(s, gr, cc, 202606)
        self.assertEqual(row(r, 202605).StockOut_Opening_Flag, 1)
        self.assertEqual(row(r, 202605).Hindsight_StockOut_Flag, 0)   # 400 arrived in the month
        self.assertEqual(row(r, 202606).Hindsight_StockOut_Flag, 1)


class LeadMaster(unittest.TestCase):
    def test_leadtime_file_parsed_and_validated(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "LeadTime.csv"
            p.write_text("\ufeffcode,PlanningPeriodInMonths\n600001,3\n600002,0\n600003,8\n", encoding="utf-8")
            m = B.lead_time_master(Path(t)).set_index("ItemCode").Lead_Time_Months
            self.assertEqual(m.to_dict(), {600001: 3, 600002: 0, 600003: 8})
            p.write_text("code,PlanningPeriodInMonths\n600001,3\n600001,4\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "conflicting"):
                B.lead_time_master(Path(t))
            p.unlink()
            self.assertIsNone(B.lead_time_master(Path(t)))


@unittest.skipUnless((B.RAW_DIR / "PrimaryGRN.csv").exists(), "raw supply files not present")
class RealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from Forecast_Net.data_prep import load_sales
        cls.raw = B.load_raw()
        cls.sales = load_sales()
        cls.full = B.build_supply_monthly(cls.sales, cls.raw["gr"], cls.raw["cc"], 202610)

    def test_keys_unique_and_match_sales(self):
        s = self.sales[self.sales.Time_Index <= 202610]
        self.assertEqual(len(self.full), len(s))
        self.assertFalse(self.full.duplicated(["ItemCode", "Time_Index"]).any())

    def test_no_future_information(self):
        cut = pd.Timestamp("2026-06-30")
        gr = self.raw["gr"][self.raw["gr"].DocDate <= cut]
        cc = self.raw["cc"][self.raw["cc"].POCreateDate <= cut]
        part = B.build_supply_monthly(self.sales, gr, cc, 202606)
        a = self.full[self.full.Time_Index <= 202606].sort_values(["ItemCode", "Time_Index"]).reset_index(drop=True)
        b = part.sort_values(["ItemCode", "Time_Index"]).reset_index(drop=True)
        cols = [c for c in a.columns if c.startswith(("Receipt_", "Ordered_", "Open_PO_"))]
        pd.testing.assert_frame_equal(a[cols], b[cols])

    def test_receipts_reconcile_with_stock_movement(self):
        x = self.sales.merge(self.full, on=["ItemCode", "Time_Index"]).sort_values(["ItemCode", "Time_Index"])
        x["nxt"] = x.groupby("ItemCode").Total_Primary_Inventory_Qty.shift(-1)
        x["inf"] = x.nxt - x.Total_Primary_Inventory_Qty + x.Primary_Sales_Qty
        w = x[x.Time_Index.between(202401, 202609) & x.nxt.notna()]
        ratio = w.inf.sum() / w.Receipt_Qty.sum()
        self.assertTrue(0.9 <= ratio <= 1.1, ratio)


if __name__ == "__main__":
    unittest.main()
