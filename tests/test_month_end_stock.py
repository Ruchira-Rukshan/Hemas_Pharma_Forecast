"""python -m unittest tests.test_month_end_stock -v   (run from the project root)

Month-end stock features (added 15 Dec 2026, EXPERIMENTS_DW_FEATURES_2026-12-15.md, E1):
no look-ahead, no November leakage, a hard stop when the stock file is missing or stale,
and a strict reader for the Databricks feed.
"""
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Forecast_Net import config as C                                     # noqa: E402
from Forecast_Net import month_end_stock as MES                          # noqa: E402
from Forecast_Net.data_prep import prepare_history, ym_to_t              # noqa: E402
from Forecast_Net.model import FEATURES_BASE, build_features, check_month_end_inputs, forecast_origin  # noqa: E402

TODAY = date(2026, 12, 15)
HAVE_FILE = C.MONTH_END_STOCK_PATH.exists()


def _toy_history(months=30, items=(1, 2, 3)):
    rows = []
    for i in items:
        for k in range(months):
            t = ym_to_t(202401) + k
            ym = (t // 12) * 100 + t % 12 + 1
            rows.append(dict(ItemCode=i, t=t, YM=ym, y=100.0 + 10 * i + k, Free_Qty=0.0, Return_Qty=0.0,
                             Distributor_Inventory_Qty=50.0, Primary_Sales_Qty=100.0,
                             Available_Primary_Inventory_Qty=200.0, Bonus_Flag=0, Supply_Constraint_Flag=0,
                             Distributor_Buffer_Flag=0, WH_End_Qty=300.0 + k, DB_End_Qty=40.0 + k))
    return pd.DataFrame(rows)


class Features(unittest.TestCase):
    def test_features_use_only_month_t(self):
        h = _toy_history()
        f1 = build_features(h)
        h2 = h.copy()
        h2.loc[h2.YM > 202506, ["WH_End_Qty", "DB_End_Qty"]] = 9e9      # change the future only
        f2 = build_features(h2)
        cols = C.MONTH_END_FEATURES
        past = f1.YM <= 202506
        pd.testing.assert_frame_equal(f1.loc[past, cols].reset_index(drop=True),
                                      f2.loc[past, cols].reset_index(drop=True))

    def test_values(self):
        f = build_features(_toy_history())
        r = f.iloc[10]
        self.assertAlmostEqual(r.wh_end_r, r.WH_End_Qty / r.scale)
        self.assertAlmostEqual(r.stock_end_cover, min(24, (r.WH_End_Qty + r.DB_End_Qty) / max(r.ma3_raw, 1)))

    def test_no_columns_no_features(self):
        f = build_features(_toy_history().drop(columns=["WH_End_Qty", "DB_End_Qty"]))
        self.assertFalse(set(C.MONTH_END_FEATURES) & set(f.columns))


class Guard(unittest.TestCase):
    CFG = dict(learning_rate=0.1, num_leaves=7, min_data_in_leaf=5, rounds=5, extra_features=C.MONTH_END_FEATURES)

    def test_missing_stock_refuses(self):
        feat = build_features(_toy_history().drop(columns=["WH_End_Qty", "DB_End_Qty"]))
        with self.assertRaisesRegex(ValueError, "no month-end stock"):
            forecast_origin(feat, 202605, self.CFG, (1,))

    def test_stale_stock_refuses(self):
        h = _toy_history()
        h.loc[h.YM == 202605, ["WH_End_Qty", "DB_End_Qty"]] = np.nan    # origin month not loaded
        with self.assertRaisesRegex(ValueError, "covers only 0%"):
            forecast_origin(build_features(h), 202605, self.CFG, (1,))

    def test_model_without_features_ignores_stock(self):
        anchor = pd.DataFrame({"x": [1]})
        check_month_end_inputs(pd.DataFrame(), anchor, list(FEATURES_BASE), 202605)   # no error

    def test_long_horizons_unchanged(self):
        """With extra_features_max_h=2, M+3 must equal the model without month-end stock."""
        feat = build_features(_toy_history())
        plain = {k: v for k, v in self.CFG.items() if k != "extra_features"}
        a = forecast_origin(feat, 202605, plain, (3,))
        b = forecast_origin(feat, 202605, dict(self.CFG, extra_features_max_h=2), (3,))
        pd.testing.assert_series_equal(a.Forecast_Qty, b.Forecast_Qty)

    def test_long_horizons_need_no_stock(self):
        h = _toy_history()
        h.loc[h.YM == 202605, ["WH_End_Qty", "DB_End_Qty"]] = np.nan
        forecast_origin(build_features(h), 202605, dict(self.CFG, extra_features_max_h=2), (3, 4))   # no error

    def test_forecast_runs_with_stock(self):
        fc = forecast_origin(build_features(_toy_history()), 202605, self.CFG, (1, 2))
        self.assertEqual(len(fc), 6)
        self.assertTrue(np.isfinite(fc.Forecast_Qty).all())


class FeedReader(unittest.TestCase):
    def _feed(self, **over):
        d = pd.DataFrame({"year": [2026, 2026], "monthno": [9, 10], "itemcode": [600001, 600001],
                          "Available_Primary_Inventory_Qty": [10.0, 20.0], "Distributor_Inventory_Qty": [1.0, 2.0]})
        for k, v in over.items():
            d[k] = v
        return d

    def test_v1_columns(self):
        out = MES.from_feed(self._feed())
        self.assertEqual(out.YM.tolist(), [202609, 202610])
        self.assertEqual(out.WH_End_Qty.tolist(), [10.0, 20.0])

    def test_rejects_duplicates(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            MES.from_feed(self._feed(monthno=[10, 10]))

    def test_rejects_negative_stock(self):
        with self.assertRaisesRegex(ValueError, "negative"):
            MES.from_feed(self._feed(Distributor_Inventory_Qty=[-1.0, 2.0]))

    def test_rejects_other_files(self):
        with self.assertRaisesRegex(ValueError, "not sales_forecast_input"):
            MES.from_feed(pd.DataFrame({"a": [1]}))


@unittest.skipUnless(HAVE_FILE, "data/month_end_stock.csv not built")
class NoNovemberLeak(unittest.TestCase):
    def test_file_has_november_but_history_does_not(self):
        me = MES.load_month_end_stock()
        self.assertTrue((me.YM == 202611).any(), "test assumes the file reaches November")
        h, _, info = prepare_history(202610, today=TODAY)
        self.assertEqual(h.YM.max(), 202610)
        self.assertIn("WH_End_Qty", h.columns)
        self.assertGreater(info["month_end_stock"]["coverage_at_cutoff"], C.MIN_MONTH_END_COVERAGE)

    def test_stock_is_month_end_not_opening(self):
        """Feed month-end stock of month t == sales.csv opening stock of month t+1 for distributors."""
        h, _, _ = prepare_history(202610, today=TODAY)
        d = h.sort_values(["ItemCode", "t"])
        nxt = d.groupby("ItemCode")["Distributor_Inventory_Qty"].shift(-1)
        ok = d["DB_End_Qty"].notna() & nxt.notna() & (nxt > 0)
        self.assertGreater(((d.loc[ok, "DB_End_Qty"] - nxt[ok]).abs() <= 1).mean(), 0.95)


if __name__ == "__main__":
    unittest.main()
