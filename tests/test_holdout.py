"""python -m unittest tests.test_holdout -v   (run from the project root)

November 2026 is a TEST month (decision 10 Dec 2026): it may be used to score forecasts but never to
train, tune, build features or supply data (Forecast_Net/config.py MAX_TRAIN_MONTH).
"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Forecast_Net import config as C                                                   # noqa: E402
from Forecast_Net.data_prep import (detect_last_closed, load_focus, load_sales,        # noqa: E402
                                    load_test_actuals, prepare_history)

NOV_FILE = ROOT / "data" / "test_actuals" / "November_2026_Sales_All_Columns.xlsx"
TODAY = date(2026, 12, 10)


def _sales_with_full_november() -> pd.DataFrame:
    """sales.csv as it will look once November is fully re-extracted: October copied into November."""
    raw = load_sales()
    oct_ = raw[raw.YM == 202610].copy()
    nov = oct_.assign(MonthNo=11, YM=202611, t=oct_.t + 1, Time_Index=202611)
    return pd.concat([raw[raw.YM != 202611], nov], ignore_index=True)


class TrainingCap(unittest.TestCase):
    def test_cap_is_october(self):
        self.assertEqual(C.MAX_TRAIN_MONTH, 202610)

    def test_full_november_is_held_out_for_training(self):
        raw = _sales_with_full_november()
        last, notes = detect_last_closed(raw, load_focus(), TODAY, strict=False)
        self.assertEqual(last, 202610)
        self.assertTrue(any("held out" in n for n in notes))

    def test_scoring_can_see_november(self):
        last, _ = detect_last_closed(_sales_with_full_november(), load_focus(), TODAY, strict=False, cap=False)
        self.assertEqual(last, 202611)

    def test_history_never_contains_november(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sales.csv"
            _sales_with_full_november().drop(columns=["YM", "t"]).to_csv(path, index=False)
            h, _, info = prepare_history(202610, today=TODAY, sales_path=path)
            self.assertEqual(h.YM.max(), 202610)
            self.assertEqual(info["last_closed"], 202610)
            with self.assertRaisesRegex(ValueError, "after the last closed"):
                prepare_history(202611, today=TODAY, sales_path=path)


@unittest.skipUnless(NOV_FILE.exists(), "November test file not present")
class NovemberTestFile(unittest.TestCase):
    def test_loads_as_actuals(self):
        d = load_test_actuals(NOV_FILE)
        self.assertEqual(set(d.YM), {202611})
        self.assertEqual(d.ItemCode.duplicated().sum(), 0)
        self.assertTrue((d.actual >= 0).all())
        self.assertGreater(d.actual.sum(), 4_000_000)          # complete month, not the partial extract

    def test_not_in_training_sales(self):
        """The test file is not merged into sales.csv: sales.csv November is still the partial extract."""
        raw = load_sales()
        self.assertLess(raw.loc[raw.YM == 202611, C.TARGET_COL].sum(),
                        load_test_actuals(NOV_FILE).actual.sum() * 0.7)


if __name__ == "__main__":
    unittest.main()
