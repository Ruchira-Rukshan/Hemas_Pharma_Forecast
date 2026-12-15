"""python -m unittest tests.test_minmax -v"""
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import minmax as M        # noqa: E402

MONTHS = ["2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"]


def setup(tmp, stock=0, demand=100, tobegrn=None):
    fc = pd.DataFrame([dict(ItemCode=1, Forecast_Month=m, Horizon=f"M+{i + 1}", Forecast_Qty=demand)
                       for i, m in enumerate(MONTHS)])
    sales = pd.DataFrame([dict(ItemCode=1, Time_Index=202611, Available_Primary_Inventory_Qty=stock,
                               Inspection_Stock_Qty=0, Distributor_Inventory_Qty=0, Net_Sales_Qty=999999)])
    pd.DataFrame({"ItemCode": [], "DocDate": [], "Qty": []}).to_csv(Path(tmp) / "PrimaryGRN.csv", index=False)
    rows = tobegrn or []
    pd.DataFrame({"ItemCode": [r[0] for r in rows], "DeliveryDate": [r[1] for r in rows],
                  "OpenQty": [r[2] for r in rows], "UnitOfMeasure": ["EA"] * len(rows),
                  "CreationDate": ["2026-11-30"] * len(rows)}).to_csv(Path(tmp) / "ToBeGRNs.csv", index=False)
    return fc, sales


class MinMax(unittest.TestCase):
    def run_(self, tmp, lead=2, **kw):
        fc, sales = setup(tmp, **kw)
        return M.compute(fc, sales, Path(tmp), MONTHS, [1], pd.Series({1: lead})).iloc[0]

    def test_levels(self):
        with tempfile.TemporaryDirectory() as t:
            r = self.run_(t, lead=2, stock=0)          # window = 3 months x 100
            self.assertEqual(r.Window_Months, 3)
            self.assertEqual(r.Min, round(M.MULTIPLIER * 300))
            self.assertEqual(r.Max, round(M.MULTIPLIER * 300 + 100))

    def test_order_up_to_max_counts_incoming(self):
        with tempfile.TemporaryDirectory() as t:
            r = self.run_(t, lead=2, stock=100, tobegrn=[(1, "2027-01-10", 50), (1, "2027-04-10", 999)])
            self.assertEqual(r.Position, 150)          # April delivery is outside the 3-month window
            self.assertEqual(r.Action, "ORDER up to Max")
            self.assertEqual(r.Order_Qty, round(M.MULTIPLIER * 300 + 100 - 150))

    def test_ok_and_excess(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(self.run_(t, lead=2, stock=600).Action, "OK")
            self.assertEqual(self.run_(t, lead=2, stock=100000).Action, "EXCESS stock - do not order")

    def test_window_capped_at_6(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(self.run_(t, lead=12, stock=0).Window_Months, 6)

    def test_held_out_month_sales_are_never_read(self):
        with tempfile.TemporaryDirectory() as t:
            fc, sales = setup(t, stock=100)
            a = M.compute(fc, sales, Path(t), MONTHS, [1], pd.Series({1: 2}))
            b = M.compute(fc, sales.assign(Net_Sales_Qty=-5), Path(t), MONTHS, [1], pd.Series({1: 2}))
            pd.testing.assert_frame_equal(a, b)


if __name__ == "__main__":
    unittest.main()
