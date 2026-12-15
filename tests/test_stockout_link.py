"""python -m unittest tests.test_stockout_link -v   (run from the project root)

Contract between the forecast system and the stock-out system (Forecast_Net/stockout_link.py).
"""
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from Forecast_Net.stockout_link import (ContractError, apply_flags, check_forecast_for_stockout,  # noqa: E402
                                        flags_summary, validate_flags)

TODAY = date(2026, 12, 10)          # last closed calendar month = 202611


def _flags(**over):
    d = pd.DataFrame({"ItemCode": [1, 1, 2], "YM": [202609, 202610, 202610], "StockOut_Flag": [0, 1, 0]})
    for k, v in over.items():
        d[k] = v
    return d


def _forecast(origin="2026-10", n_sku=2):
    rows = []
    for sku in range(1, n_sku + 1):
        for k in range(1, 7):
            rows.append(dict(ItemCode=sku, Horizon=f"M+{k}", Forecast_Month=f"2027-{k:02d}", Forecast_Qty=10.0,
                             Demand_Qty=15.0, Lower_80=5.0, Upper_80=20.0, Reliability="High",
                             Run_ID="FNET_x", History_Base_Month=origin))
    return pd.DataFrame(rows)


class FlagsFile(unittest.TestCase):
    def test_valid_file_passes(self):
        f, w = validate_flags(_flags(), TODAY)
        self.assertEqual(len(f), 3)
        self.assertEqual(w, [])

    def test_missing_column_rejected(self):
        with self.assertRaisesRegex(ContractError, "missing columns"):
            validate_flags(_flags().drop(columns="StockOut_Flag"), TODAY)

    def test_flag_must_be_0_or_1(self):
        with self.assertRaisesRegex(ContractError, "0 or 1"):
            validate_flags(_flags(StockOut_Flag=[0, 2, 1]), TODAY)

    def test_duplicates_rejected(self):
        with self.assertRaisesRegex(ContractError, "duplicate"):
            validate_flags(_flags(YM=[202610, 202610, 202610]), TODAY)

    def test_open_month_dropped(self):
        f, w = validate_flags(_flags(YM=[202610, 202611, 202612]), TODAY)    # December has not closed
        self.assertEqual(sorted(f.YM), [202610, 202611])
        self.assertTrue(w and "not yet closed" in w[0])

    def test_apply_overrides_only_matching_rows(self):
        sup = pd.DataFrame({"ItemCode": [1, 1, 2, 3], "Time_Index": [202609, 202610, 202610, 202610],
                            "Hindsight_StockOut_Flag": [1, 0, 1, 1]})
        out = apply_flags(sup, validate_flags(_flags(), TODAY)[0])
        self.assertEqual(out.Hindsight_StockOut_Flag.tolist(), [0, 1, 0, 1])   # SKU 3: no system row -> rule
        self.assertEqual(out.StockOut_Flag_Source.tolist(),
                         ["stockout_system"] * 3 + ["cover_rule"])
        self.assertEqual(flags_summary(out)["rows_from_stockout_system"], 3)

    def test_no_file_keeps_cover_rule(self):
        sup = pd.DataFrame({"ItemCode": [1], "Time_Index": [202610], "Hindsight_StockOut_Flag": [1]})
        out = apply_flags(sup, None)
        self.assertEqual(out.Hindsight_StockOut_Flag.tolist(), [1])
        self.assertEqual(flags_summary(out)["source"], "cover_rule")


class ForecastFile(unittest.TestCase):
    def test_current_forecast_accepted(self):
        r = check_forecast_for_stockout(_forecast("2026-11"), TODAY)
        self.assertEqual((r["origin"], r["lag_months"], r["warnings"]), (202611, 0, []))

    def test_one_month_behind_warns(self):
        r = check_forecast_for_stockout(_forecast("2026-10"), TODAY)
        self.assertEqual(r["lag_months"], 1)
        self.assertTrue(r["warnings"])

    def test_two_months_behind_refused(self):
        with self.assertRaisesRegex(ContractError, "behind"):
            check_forecast_for_stockout(_forecast("2026-09"), TODAY)

    def test_demand_column_required(self):
        with self.assertRaisesRegex(ContractError, "Demand_Qty"):
            check_forecast_for_stockout(_forecast().drop(columns="Demand_Qty"), TODAY)

    def test_mixed_runs_refused(self):
        fc = _forecast()
        fc.loc[0, "Run_ID"] = "OTHER"
        with self.assertRaisesRegex(ContractError, "mixes"):
            check_forecast_for_stockout(fc, TODAY)

    def test_negative_demand_refused(self):
        fc = _forecast()
        fc.loc[0, "Demand_Qty"] = -1
        with self.assertRaisesRegex(ContractError, "Demand_Qty"):
            check_forecast_for_stockout(fc, TODAY)


class HorizonProjection(unittest.TestCase):
    """Backend stock projection must use Demand_Qty, not the sales forecast."""

    @classmethod
    def setUpClass(cls):
        from engines.horizon_inventory_engine import build_horizon_projection_table
        cls.build = staticmethod(build_horizon_projection_table)
        cls.inv = pd.DataFrame({"ItemCode": [1], "Distributor_Trade_Qty": [30.0], "Primary_Trade_Qty": [0.0],
                                "Base_Month": ["2026-11"]})

    def test_projects_with_demand(self):
        r = self.build(self.inv, _forecast(n_sku=1))
        self.assertEqual(r.Projection_Basis.iloc[0], "Demand_Qty")
        self.assertEqual(r.Forecast_Qty.iloc[0], 10.0)                    # sales forecast kept for display
        self.assertEqual(r.Projected_Closing_Stock.tolist()[:3], [15.0, 0.0, -15.0])   # 30 - 15 - 15 ...
        self.assertIn("Upper_80", r.columns)

    def test_falls_back_to_sales_forecast(self):
        r = self.build(self.inv, _forecast(n_sku=1).drop(columns="Demand_Qty"))
        self.assertEqual(r.Projection_Basis.iloc[0], "Forecast_Qty")
        self.assertEqual(r.Projected_Closing_Stock.iloc[0], 20.0)


@unittest.skipUnless((ROOT / "data" / "supply_monthly.csv").exists(), "supply_monthly.csv not built")
class FlagsNoLeakage(unittest.TestCase):
    """Flags for months after the origin must not change the demand forecast."""

    def test_flags_after_origin_ignored(self):
        from Forecast_Net.data_prep import prepare_history
        from Forecast_Net.model import add_supply_features, build_features, forecast_origin
        h, _, _ = prepare_history(202604, today=date(2026, 11, 26))
        sup = pd.read_csv(ROOT / "data" / "supply_monthly.csv")
        skus = sup.ItemCode.unique()[:300]
        late = pd.DataFrame({"ItemCode": np.repeat(skus, 2), "YM": np.tile([202605, 202606], len(skus)),
                             "StockOut_Flag": 1})
        cfg = dict(learning_rate=0.1, num_leaves=15, min_data_in_leaf=50, rounds=60, clean_stockout_targets=True)
        feat = build_features(h)
        a = forecast_origin(add_supply_features(feat, apply_flags(sup, None)), 202604, cfg, (1, 3))
        b = forecast_origin(add_supply_features(feat, apply_flags(sup, late)), 202604, cfg, (1, 3))
        np.testing.assert_allclose(a.sort_values(["ItemCode", "h"]).Forecast_Qty,
                                   b.sort_values(["ItemCode", "h"]).Forecast_Qty)


@unittest.skipUnless((ROOT / "data" / "raw_supply" / "ToBeGRNs.csv").exists(), "raw supply files not present")
class LiveHorizonMatchesExceptionList(unittest.TestCase):
    """Dashboard Horizon page and the supply exception list must project the same stock."""

    def test_same_end_stock_and_lost_units(self):
        from Forecast_Net.data_prep import load_sales
        from Forecast_Net.exceptions import latest_run, project
        from engines.horizon_inventory_engine import build_horizon_projection_table
        from services.horizon_service import load_live_inventory_and_supply
        _, man, fc = latest_run()
        months = list(man["forecast_months"])
        ex = project(fc, load_sales(), ROOT / "data" / "raw_supply", months).set_index("ItemCode")
        inv, sup, info = load_live_inventory_and_supply(fc)
        self.assertEqual(info["opening_stock_month"], months[0])
        h = build_horizon_projection_table(inv, fc, sup)
        h["ItemCode"] = h.ItemCode.astype(int)
        for m in months:
            g = h[h.Forecast_Month == m].set_index("ItemCode")
            np.testing.assert_allclose(g.Projected_Closing_Stock.clip(lower=0), ex.loc[g.index, f"End stock {m}"], atol=0.51)
            np.testing.assert_allclose(g.Unmet_Demand, ex.loc[g.index, f"Lost {m}"], atol=0.51)


if __name__ == "__main__":
    unittest.main()
