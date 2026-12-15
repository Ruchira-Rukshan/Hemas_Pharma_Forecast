"""python -m unittest tests.test_scope -v"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import scope as SC                                  # noqa: E402
from Forecast_Net.data_prep import load_sales, prepare_history       # noqa: E402
from Forecast_Net.model import build_features, forecast_origin       # noqa: E402

FAST = dict(learning_rate=0.1, num_leaves=15, min_data_in_leaf=50, rounds=60)
TODAY = date(2026, 11, 26)


class Universe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = load_sales()
        cls.codes, cls.info = SC.forecast_universe(cls.raw, 202610)

    def test_only_active_and_selling(self):
        st = self.raw.sort_values("YM").groupby("ItemCode").Statusnumber.last()
        self.assertTrue((st.reindex(self.codes) == 1).all())
        r = self.raw[(self.raw.YM > 202510) & (self.raw.YM <= 202610)]
        sold = r.groupby("ItemCode").Net_Sales_Qty.apply(lambda v: v.clip(lower=0).sum())
        self.assertTrue((sold.reindex(self.codes) > 0).all())
        self.assertGreater(self.info["dormant_active_not_forecast"], 0)

    def test_new_launch_included_without_focus_list(self):
        self.assertIn(612557, self.codes)          # active, launched Jan 2026, not on FocusItemCodes.xlsx

    def test_overrides(self):
        old = SC.OVERRIDES
        with tempfile.TemporaryDirectory() as t:
            SC.OVERRIDES = Path(t) / "o.csv"
            pd.DataFrame({"ItemCode": [612557], "Action": ["exclude"]}).to_csv(SC.OVERRIDES, index=False)
            codes, info = SC.forecast_universe(self.raw, 202610)
            self.assertNotIn(612557, codes)
            self.assertEqual(info["override_removed"], [612557])
        SC.OVERRIDES = old


class Dormant(unittest.TestCase):
    def test_dormant_listed_and_rows_have_no_forecast(self):
        raw = load_sales()
        codes, info = SC.forecast_universe(raw, 202610)
        st = raw.sort_values("YM").groupby("ItemCode").Statusnumber.last()
        self.assertEqual(len(codes) + len(info["dormant"]), int((st == 1).sum()))   # every active product
        self.assertFalse(set(codes) & set(info["dormant"]))
        fc = pd.DataFrame([dict(ItemCode=1, h=1, Horizon="M+1", Forecast_Qty=5.0, Used_Model="LGBM_DIRECT",
                                Reliability="High", Reliability_Reasons="", Lower_80=4.0, Upper_80=6.0,
                                Product_Segment="Established")])
        out = SC.add_dormant_rows(fc, [2, 3], 202610, (1, 2))
        d = out[out.Product_Segment == "Dormant"]
        self.assertEqual(len(d), 4)
        self.assertTrue((d.Forecast_Qty == 0).all() and (d.Used_Model == "DORMANT").all())
        self.assertTrue((d.Reliability == "Low").all())


class AgeRules(unittest.TestCase):
    def test_rules_by_age_and_horizon(self):
        feat = pd.DataFrame({"ItemCode": [1, 2, 3, 4], "t": [100] * 4, "hist_len": [1, 4, 7, 10],
                             "lag0": [1.0] * 4, "lag1": [np.nan, 0.5, 0.5, 0.5], "scale": [100.0] * 4})
        fc = pd.DataFrame([dict(ItemCode=k, h=h, Forecast_Qty=999.0, AI_Forecast_Qty=999.0, Used_Model="LGBM_DIRECT",
                                Routing_Reason="OK", Blend_Weight_AI=1.0, Fallback_Used=0)
                           for k in (1, 2, 3, 4) for h in (1, 2)])
        origin = (100 // 12) * 100 + 100 % 12 + 1
        o = SC.apply_age_rules(fc, feat, origin).set_index(["ItemCode", "h"])
        self.assertEqual(o.loc[(1, 1), "Forecast_Qty"], 100)        # age 1: last month
        self.assertEqual(o.loc[(1, 2), "Forecast_Qty"], 100)
        self.assertEqual(o.loc[(2, 1), "Forecast_Qty"], 100)        # age 4: last month next month
        self.assertEqual(o.loc[(2, 2), "Forecast_Qty"], 75)         #        average of 2 later
        self.assertEqual(o.loc[(3, 1), "Forecast_Qty"], 75)         # age 7: average of 2
        self.assertEqual(o.loc[(4, 1), "Forecast_Qty"], 999)        # age 10: main model untouched
        self.assertEqual(o.loc[(4, 1), "Product_Segment"], "Established")
        self.assertEqual(o.loc[(1, 1), "Product_Segment"], "New")


class NoLeakageActiveScope(unittest.TestCase):
    def test_forecast_ignores_data_after_origin(self):
        raw = load_sales()
        codes, _ = SC.forecast_universe(raw, 202604)
        hs, _, _ = prepare_history(202604, today=TODAY, codes=codes)
        hl, _, _ = prepare_history(202607, today=TODAY, codes=codes)
        out = []
        for h in (hs, hl):
            f = build_features(h)
            fc = SC.apply_age_rules(forecast_origin(f, 202604, FAST, (1, 3)), f, 202604)
            out.append(fc.sort_values(["ItemCode", "h"]).reset_index(drop=True))
        np.testing.assert_allclose(out[0].Forecast_Qty, out[1].Forecast_Qty)
        self.assertGreater((out[0].Product_Segment == "New").sum(), 0)


if __name__ == "__main__":
    unittest.main()
