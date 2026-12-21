"""python -m unittest tests.test_forecast_net -v   (run from the project root)"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Forecast_Net import config as C                                   # noqa: E402
from Forecast_Net.data_prep import (detect_last_closed, load_focus,     # noqa: E402
                                    load_sales, prepare_history, write_legacy_file)
from Forecast_Net.model import add_cold_start, build_features, forecast_origin  # noqa: E402

FAST = dict(learning_rate=0.1, num_leaves=15, min_data_in_leaf=50, rounds=60)
TODAY = date(2026, 11, 26)


class ClosedMonthGuard(unittest.TestCase):
    def test_current_month_excluded(self):
        last, notes = detect_last_closed(load_sales(), load_focus(), TODAY)
        self.assertEqual(last, 202610)
        self.assertTrue(any("202611" in n for n in notes))

    def test_partial_month_rejected(self):
        raw = load_sales()
        raw.loc[raw.YM == 202610, C.TARGET_COL] //= 3        # fake a half-loaded October
        with self.assertRaisesRegex(ValueError, "looks partial"):
            detect_last_closed(raw, load_focus(), TODAY)

    def test_cutoff_after_last_closed_rejected(self):
        with self.assertRaisesRegex(ValueError, "after the last closed"):
            prepare_history(202611, today=TODAY)


class NoLeakage(unittest.TestCase):
    def test_origin_forecast_ignores_later_data(self):
        origin = 202604
        h_short, _, _ = prepare_history(origin, today=TODAY)
        h_long, _, _ = prepare_history(202607, today=TODAY)
        a = forecast_origin(build_features(h_short), origin, FAST, (1, 3))
        b = forecast_origin(build_features(h_long), origin, FAST, (1, 3))
        a, b = (x.sort_values(["ItemCode", "h"]).reset_index(drop=True) for x in (a, b))
        np.testing.assert_allclose(a.Forecast_Qty, b.Forecast_Qty)

    def test_history_never_exceeds_cutoff(self):
        h, _, _ = prepare_history(202607, today=TODAY)
        self.assertEqual(h.YM.max(), 202607)

    def test_negative_target_clipped(self):
        h, _, info = prepare_history(202607, today=TODAY)
        self.assertGreater(info["target_negative_rows_clipped_to_0"], 0)
        self.assertTrue((h.y >= 0).all())


class OutputContract(unittest.TestCase):
    def test_every_active_product_by_6(self):
        h, focus, info = prepare_history(202607, today=TODAY)
        self.assertIn("active products", info["focus_file"])
        fc = add_cold_start(forecast_origin(build_features(h), 202607, FAST), focus, 202607)
        self.assertEqual(len(fc), len(focus) * 6)
        self.assertEqual(set(fc.ItemCode), set(focus))
        self.assertFalse(fc.duplicated(["ItemCode", "Horizon"]).any())
        self.assertTrue((fc.Forecast_Qty >= 0).all() and np.isfinite(fc.Forecast_Qty).all())

    @unittest.skipUnless(C.FOCUS_PATH.exists(), "fixed 728 list not present")
    def test_728_by_6_with_cold_start(self):
        """The fixed list (FORECAST_FOCUS=file) still works as before."""
        h, focus, _ = prepare_history(202607, today=TODAY, focus_path=C.FOCUS_PATH)
        fc = add_cold_start(forecast_origin(build_features(h), 202607, FAST), focus, 202607)
        self.assertEqual(len(fc), len(focus) * 6)
        self.assertFalse(fc.duplicated(["ItemCode", "Horizon"]).any())
        self.assertTrue((fc.Forecast_Qty >= 0).all() and np.isfinite(fc.Forecast_Qty).all())
        cold = fc[fc.Used_Model == "COLD_START"]
        self.assertEqual(set(cold.ItemCode), {612103})
        self.assertTrue((cold.Forecast_Qty == 0).all())


class V2Extras(unittest.TestCase):
    def test_intervals_bracket_forecast_and_status_rule(self):
        from Forecast_Net.model import add_classes_and_intervals, apply_status_rule
        h, focus, _ = prepare_history(202607, today=TODAY)
        fc = add_cold_start(forecast_origin(build_features(h), 202607, FAST), focus, 202607)
        table = [{"h": k, "group": g, "q_lo": -0.4, "q_hi": 0.5} for k in range(1, 7) for g in "ABC"]
        fc = add_classes_and_intervals(fc, h, 202607, {"intervals": {"table": table}})
        ok = fc.Used_Model != "COLD_START"
        self.assertTrue((fc.loc[ok, "Lower_80"] <= fc.loc[ok, "Forecast_Qty"] + 1e-9).all())
        self.assertTrue((fc.loc[ok, "Upper_80"] >= fc.loc[ok, "Forecast_Qty"] - 1e-9).all())
        self.assertTrue((fc.loc[ok, "Lower_80"] >= 0).all())
        self.assertTrue(set(fc.ABC_Class) <= {"A", "B", "C"})
        status = pd.Series({s: (4 if i % 2 else 1) for i, s in enumerate(fc.ItemCode.unique())})
        r = apply_status_rule(fc, status)
        disc = r.ItemCode.map(status) == 4
        self.assertTrue((r.loc[disc & (r.h >= 3), "Forecast_Qty"] == 0).all())
        self.assertTrue((r.loc[~disc, "Forecast_Qty"] == r.loc[~disc, "Forecast_Qty_Model"]).all())


@unittest.skipUnless((ROOT / "data" / "supply_monthly.csv").exists(), "supply_monthly.csv not built")
class DemandModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from Forecast_Net.model import add_supply_features
        cls.add = staticmethod(add_supply_features)
        cls.h, _, _ = prepare_history(202604, today=TODAY)
        cls.supply = pd.read_csv(ROOT / "data" / "supply_monthly.csv")
        cls.cfg = dict(FAST, clean_stockout_targets=True)

    def _fc(self, supply):
        f = forecast_origin(self.add(build_features(self.h), supply), 202604, self.cfg, (1, 3))
        return f.sort_values(["ItemCode", "h"]).reset_index(drop=True)

    def test_demand_ignores_supply_after_origin(self):
        a = self._fc(self.supply)
        b = self._fc(self.supply[self.supply.Time_Index <= 202604])
        np.testing.assert_allclose(a.Forecast_Qty, b.Forecast_Qty)

    def test_demand_equals_sales_without_stockouts(self):
        s0 = self.supply.assign(Hindsight_StockOut_Flag=0)
        d = self._fc(s0)
        base = forecast_origin(build_features(self.h), 202604, FAST, (1, 3)).sort_values(["ItemCode", "h"]).reset_index(drop=True)
        np.testing.assert_allclose(d.Forecast_Qty, base.Forecast_Qty)


@unittest.skipUnless((ROOT / "data" / "supply_monthly.csv").exists(), "supply_monthly.csv not built")
class Reliability(unittest.TestCase):
    def test_signals_use_only_data_up_to_origin(self):
        from Forecast_Net.reliability import grade, sku_signals
        sup = pd.read_csv(ROOT / "data" / "supply_monthly.csv")
        h_long, _, _ = prepare_history(202607, today=TODAY)
        h_short, _, _ = prepare_history(202604, today=TODAY)
        a = grade(sku_signals(h_long, 202604, sup))
        b = grade(sku_signals(h_short, 202604, sup[sup.Time_Index <= 202604]))
        pd.testing.assert_frame_equal(a.sort_index(), b.sort_index())
        self.assertEqual(set(a.Reliability), {"High", "Medium", "Low"})

    def test_month_end_stock_overrides_stale_stockout(self):
        from Forecast_Net.reliability import grade, sku_signals
        sup = pd.read_csv(ROOT / "data" / "supply_monthly.csv")
        h, _, _ = prepare_history(202607, today=TODAY)
        sig = sku_signals(h, 202607, sup)
        sku = sig[sig.stockout_now == 1].index[0]
        lots = pd.Series(1e9, index=sig.index)          # pretend a big delivery landed at month-end
        none = pd.Series(0.0, index=sig.index)
        r_back = grade(sku_signals(h, 202607, sup, lots)).loc[sku, "Reliability_Reasons"]
        r_short = grade(sku_signals(h, 202607, sup, none)).loc[sku, "Reliability_Reasons"]
        self.assertNotIn("stock-out now", r_back)
        self.assertIn("recovering after stock-out", r_back)
        self.assertIn("stock-out now", r_short)

    def test_cold_start_is_low_and_status_makes_low(self):
        from Forecast_Net.reliability import add_reliability
        h, focus, _ = prepare_history(202607, today=TODAY)
        fc = add_cold_start(forecast_origin(build_features(h), 202607, FAST, (1,)), focus, 202607, (1,))
        sup = pd.read_csv(ROOT / "data" / "supply_monthly.csv")
        status = pd.Series(4, index=fc.ItemCode.unique())
        r = add_reliability(fc, h, 202607, sup, status)
        self.assertTrue((r[r.Used_Model == "COLD_START"].Reliability == "Low").all())
        self.assertTrue((r.Reliability == "Low").all())


class LegacyStamp(unittest.TestCase):
    def test_legacy_file_is_stamped_and_trimmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "legacy.csv.gz"
            write_legacy_file(202607, out)
            d = pd.read_csv(out)
            self.assertTrue((d.Target_Source_Col == C.TARGET_COL).all())
            self.assertEqual(int((d.Year * 100 + d.MonthNo).max()), 202607)
            self.assertTrue((d.Secondary_Sales_Qty == d[C.TARGET_COL].clip(lower=0)).all())
            self.assertNotIn("Statusnumber", d.columns)


if __name__ == "__main__":
    unittest.main()
