import unittest
import pandas as pd
import numpy as np
import json, hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

class TestForecastingCandidateIntegrity(unittest.TestCase):
    def setUp(self):
        self.v2_path = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v2" / "candidate_forecast_horizon_v2_ma6_m2.csv"
        self.v3_path = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v3" / "candidate_forecast_horizon_v3.csv"
        self.v2_df = pd.read_csv(self.v2_path)
        self.v3_df = pd.read_csv(self.v3_path)

    def test_dimensions_and_coverage(self):
        for name, df in [("V2", self.v2_df), ("V3", self.v3_df)]:
            self.assertEqual(len(df), 4368, f"{name} must have exactly 4,368 rows (728 SKUs x 6 horizons)")
            self.assertEqual(df["ItemCode"].nunique(), 728, f"{name} must cover all 728 focus SKUs")
            self.assertEqual(set(df["Horizon"].unique()), {"M+1", "M+2", "M+3", "M+4", "M+5", "M+6"})

    def test_no_nans_or_negatives(self):
        for name, df in [("V2", self.v2_df), ("V3", self.v3_df)]:
            self.assertEqual(df["Forecast_Qty"].isna().sum(), 0, f"{name} contains NaNs in Forecast_Qty")
            self.assertTrue((df["Forecast_Qty"] >= 0).all(), f"{name} contains negative forecast values")

    def test_no_duplicate_keys(self):
        for name, df in [("V2", self.v2_df), ("V3", self.v3_df)]:
            dups = df.duplicated(["ItemCode", "Forecast_Month"]).sum()
            self.assertEqual(dups, 0, f"{name} contains {dups} duplicate (ItemCode, Forecast_Month) keys")

    def test_provenance_and_chronology_tags(self):
        for name, df in [("V2", self.v2_df), ("V3", self.v3_df)]:
            self.assertTrue((df["History_Base_Month"] == "2026-07").all(), f"{name} must only reference July 2026 history base")
            self.assertTrue(df["Forecast_Month"].str.startswith("2026-08|2026-09|2026-10|2026-11|2026-12|2027-01").all() or
                            set(df["Forecast_Month"].unique()) == {"2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01"})

    def test_champion_naming_contract(self):
        v3 = self.v3_df
        self.assertEqual(v3[v3["Horizon"] == "M+1"]["Champion_Model"].value_counts().to_dict(),
                         {"AI_MA6_BLEND_M1": 727, "AI_CHAMPION_M1": 1})
        self.assertEqual(v3[v3["Horizon"] == "M+2"]["Champion_Model"].nunique(), 1)
        self.assertEqual(v3[v3["Horizon"] == "M+2"]["Champion_Model"].iloc[0], "HYBRID_MA6_DAMPED_M2")
        self.assertEqual(v3[v3["Horizon"] == "M+3"]["Champion_Model"].iloc[0], "HYBRID_EMA3_DAMPED_M3")
        self.assertEqual(v3[v3["Horizon"] == "M+4"]["Champion_Model"].iloc[0], "HYBRID_MA6_DAMPED_M4")
        self.assertEqual(v3[v3["Horizon"] == "M+5"]["Champion_Model"].iloc[0], "HYBRID_MA6_DAMPED_M5")
        self.assertEqual(v3[v3["Horizon"] == "M+6"]["Champion_Model"].iloc[0], "HYBRID_EMA3_DAMPED_M6")

    def test_manifest_checksums(self):
        v3_dir = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v3"
        with open(v3_dir / "v3_manifest.json") as f:
            manifest = json.load(f)
        for rel_path, meta in manifest.items():
            full_p = v3_dir / rel_path
            self.assertTrue(full_p.exists(), f"Missing file: {full_p}")
            with open(full_p, "rb") as fp:
                act_sha = hashlib.sha256(fp.read()).hexdigest()
            self.assertEqual(act_sha, meta["sha256"], f"Checksum mismatch for {rel_path}")

if __name__ == "__main__":
    unittest.main()

