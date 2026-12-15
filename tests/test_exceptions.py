"""python -m unittest tests.test_exceptions -v"""
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import exceptions as X        # noqa: E402

MONTHS = ["2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"]


def setup(tmp, wh=100, dist=50, demand=60, grn_nov=0, tobegrn=None):
    fc = pd.DataFrame([dict(ItemCode=1, Forecast_Month=m, Horizon=f"M+{i + 1}", Forecast_Qty=demand,
                            Demand_Qty=demand) for i, m in enumerate(MONTHS)])
    sales = pd.DataFrame([dict(ItemCode=1, Time_Index=202611, Available_Primary_Inventory_Qty=wh,
                               Inspection_Stock_Qty=0, Distributor_Inventory_Qty=dist, Net_Sales_Qty=999999)])
    pd.DataFrame({"ItemCode": [1] if grn_nov else [], "DocDate": ["2026-11-10"] if grn_nov else [],
                  "Qty": [grn_nov] if grn_nov else []}).to_csv(Path(tmp) / "PrimaryGRN.csv", index=False)
    rows = tobegrn or []
    pd.DataFrame({"ItemCode": [r[0] for r in rows] or [], "DeliveryDate": [r[1] for r in rows] or [],
                  "OpenQty": [r[2] for r in rows] or [], "UnitOfMeasure": ["EA"] * len(rows),
                  "CreationDate": ["2026-11-30"] * max(len(rows), 1)} if rows else
                 {"ItemCode": [], "DeliveryDate": [], "OpenQty": [], "UnitOfMeasure": [],
                  "CreationDate": []}).to_csv(Path(tmp) / "ToBeGRNs.csv", index=False)
    return fc, sales


class Projection(unittest.TestCase):
    def test_stock_pool_and_lost(self):
        with tempfile.TemporaryDirectory() as t:
            fc, sales = setup(t, wh=100, dist=50, demand=60)
            o = X.project(fc, sales, Path(t), MONTHS).iloc[0]
            self.assertEqual(o.Start_Stock, 150)                 # warehouse + distributors
            self.assertEqual(o["Lost 2026-11"], 0)
            self.assertEqual(o["Lost 2026-12"], 0)
            self.assertEqual(o["Lost 2027-01"], 30)              # 150 - 120 = 30 left, demand 60
            self.assertEqual(o.First_Shortage_Month, "2027-01")

    def test_confirmed_delivery_and_overdue_shift(self):
        with tempfile.TemporaryDirectory() as t:
            fc, sales = setup(t, wh=0, dist=0, demand=50, grn_nov=50,
                              tobegrn=[(1, "2026-10-15", 50), (1, "2027-01-20", 100)])
            o = X.project(fc, sales, Path(t), MONTHS).iloc[0]
            self.assertEqual(o["Lost 2026-11"], 0)               # booked November receipt
            self.assertEqual(o["Lost 2026-12"], 0)               # overdue line assumed next month
            self.assertEqual(o["Lost 2027-01"], 0)
            self.assertEqual(o["Lost 2027-02"], 0)
            self.assertEqual(o["Lost 2027-03"], 50)

    def test_held_out_month_sales_are_never_read(self):
        with tempfile.TemporaryDirectory() as t:
            fc, sales = setup(t)
            a = X.project(fc, sales, Path(t), MONTHS)
            b = X.project(fc, sales.assign(Net_Sales_Qty=-1), Path(t), MONTHS)
            pd.testing.assert_frame_equal(a, b)


class TextColumns(unittest.TestCase):
    def test_itemcode_as_text_still_matches_by_label(self):
        with tempfile.TemporaryDirectory() as t:
            fc, sales = setup(t, wh=0, dist=0, demand=50, tobegrn=[(1, "2027-01-20", 100)])
            tb = pd.read_csv(Path(t) / "ToBeGRNs.csv")
            tb["ItemCode"] = tb["ItemCode"].astype(str) + " "          # text, with a stray space
            tb.loc[len(tb)] = ["abc", "2027-02-01", 5, "EA", "2026-11-30"]   # junk row
            tb.to_csv(Path(t) / "ToBeGRNs.csv", index=False)
            o = X.project(fc, sales, Path(t), MONTHS).iloc[0]
            self.assertEqual(str(pd.to_datetime(o.Next_Delivery).date()), "2027-01-20")
            self.assertEqual(o["Lost 2027-01"], 0)


class Actions(unittest.TestCase):
    def _row(self, short, lead, contract=0, incoming=0, status="Active"):
        lost = [0] * 6
        if short is not None:
            for i in range(MONTHS.index(short), 6):
                lost[i] = 10
        return pd.Series(dict(Lead_Time_Months=lead, Lost_List=lost, Status=status,
                              First_Shortage_Month=short, First_Risk_Month=short, Incoming_Confirmed=incoming,
                              Contract_Open_Qty=contract, Next_Delivery_str="2027-03-01"))

    def test_inside_lead_time_is_urgent_with_unavoidable_loss(self):
        text, p, unav = X.action(self._row("2026-12", 3), MONTHS)
        self.assertEqual(p, 1)
        self.assertIn("URGENT", text)
        self.assertEqual(unav, 20)                              # Dec + Jan inside 3-month lead time

    def test_after_lead_time_is_plan_or_order(self):
        self.assertEqual(X.action(self._row("2027-03", 2), MONTHS)[1], 3)
        self.assertEqual(X.action(self._row("2027-01", 2), MONTHS)[1], 2)

    def test_open_contract_shortens_lead_time(self):
        text, p, _ = X.action(self._row("2027-01", 6, contract=500), MONTHS)
        self.assertEqual(p, 3)
        self.assertIn("call off", text)

    def test_discontinued_is_phase_out(self):
        self.assertEqual(X.action(self._row("2026-11", 3, status="Discontinued/other"), MONTHS)[1], 5)


if __name__ == "__main__":
    unittest.main()
