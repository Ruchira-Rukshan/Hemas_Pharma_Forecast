# tests/test_v3_integration_e2e.py
"""
End-to-End integration verification suite for Candidate V3 frozen forecasting candidate.
Verifies:
1. Candidate V3 CSV integrity (728 SKUs, 6 horizons, 4368 rows, SHA-256 manifest match)
2. Production data immutability (forecast_horizon_latest.csv untouched)
3. Backend isolated preview routes (/api/forecast/preview/v3, sku, all)
4. Version isolation (production vs v3 in /dashboard and /agency_dashboard)
5. Edge case handling (missing history fallback, non-negativity, horizons)
"""

import os
import json
import hashlib
import unittest
import requests
import pandas as pd

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V3_DIR = os.path.join(PROJECT_DIR, "evaluation_reports", "walk_forward_verified_candidate_v3")
V3_CSV = os.path.join(V3_DIR, "candidate_forecast_horizon_v3.csv")
V3_MANIFEST = os.path.join(V3_DIR, "v3_manifest.json")
PROD_CSV = os.path.join(PROJECT_DIR, "backend", "data", "outputs", "forecast_horizon_latest.csv")

BASE_URL = "http://127.0.0.1:5001"

class TestCandidateV3Integration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        assert os.path.exists(V3_CSV), f"Candidate V3 CSV missing at {V3_CSV}"
        assert os.path.exists(V3_MANIFEST), f"Manifest missing at {V3_MANIFEST}"
        assert os.path.exists(PROD_CSV), f"Production CSV missing at {PROD_CSV}"
        cls.v3_df = pd.read_csv(V3_CSV)
        cls.prod_df = pd.read_csv(PROD_CSV)

    def test_01_v3_file_structure_and_manifest(self):
        """Verify Candidate V3 dimensions, zero duplicates, non-negativity, and SHA-256."""
        df = self.v3_df
        self.assertEqual(len(df), 4368, f"Expected 4368 rows, got {len(df)}")
        self.assertEqual(df["ItemCode"].nunique(), 728, f"Expected 728 unique SKUs, got {df['ItemCode'].nunique()}")
        
        # Check horizons
        expected_horizons = ["M+1", "M+2", "M+3", "M+4", "M+5", "M+6"]
        self.assertEqual(sorted(df["Horizon"].unique().tolist()), expected_horizons)
        
        # Check forecast months
        expected_months = ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01"]
        self.assertEqual(sorted(df["Forecast_Month"].unique().tolist()), expected_months)
        
        # Check zero duplicates
        dups = df.duplicated(subset=["ItemCode", "Forecast_Month"]).sum()
        self.assertEqual(dups, 0, f"Found {dups} duplicate SKU-month rows")
        
        # Check no negative or NaN values
        self.assertEqual(df["Forecast_Qty"].isna().sum(), 0, "Found NaNs in Forecast_Qty")
        self.assertTrue((df["Forecast_Qty"] >= 0).all(), "Found negative quantities in Forecast_Qty")
        
        # Check SHA-256 against manifest
        with open(V3_CSV, "rb") as f:
            computed_sha = hashlib.sha256(f.read()).hexdigest()
        with open(V3_MANIFEST, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        expected_sha = manifest["candidate_forecast_horizon_v3.csv"]["sha256"]
        self.assertEqual(computed_sha, expected_sha, f"SHA-256 mismatch! {computed_sha} != {expected_sha}")

    def test_02_production_forecast_immutability(self):
        """Verify production forecast_horizon_latest.csv is untouched and remains the baseline."""
        prod = self.prod_df
        prod_m1 = prod[prod["Horizon"] == "M+1"]
        prod_m1_sum = prod_m1["Forecast_Qty"].sum()
        v3_m1_sum = self.v3_df[self.v3_df["Horizon"] == "M+1"]["Forecast_Qty"].sum()
        
        # Production baseline M+1 sum is ~3.27M, while Candidate V3 M+1 sum is ~3.83M
        self.assertAlmostEqual(prod_m1_sum, 3274271.78, delta=1.0, msg="Production baseline M+1 sum was altered!")
        self.assertNotEqual(round(prod_m1_sum, 2), round(v3_m1_sum, 2), "Production baseline overwritten by V3!")

    def test_03_preview_v3_summary_api(self):
        """Verify GET /api/forecast/preview/v3 returns accurate summary metadata."""
        url = f"{BASE_URL}/api/forecast/preview/v3"
        res = requests.get(url, timeout=5)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("version"), "V3")
        self.assertEqual(data.get("status"), "FROZEN_VALIDATED")
        self.assertEqual(data.get("forecast_origin"), "2026-07-31")
        self.assertEqual(data.get("total_skus"), 728)
        self.assertEqual(data.get("total_rows"), 4368)
        self.assertAlmostEqual(data.get("m1_total_forecast_qty"), 3827502.47, delta=1.0)

    def test_04_preview_v3_sku_exact_match(self):
        """Verify GET /api/forecast/preview/v3/sku/<item_code> matches CSV for sample SKUs."""
        sample_skus = ["600308", "600310", "600311", "612103"]
        for sku in sample_skus:
            url = f"{BASE_URL}/api/forecast/preview/v3/sku/{sku}"
            res = requests.get(url, timeout=5)
            self.assertEqual(res.status_code, 200, f"Failed for SKU {sku}")
            payload = res.json()
            self.assertTrue(payload.get("ok"))
            self.assertEqual(len(payload["horizon_forecast"]), 6)
            
            # Compare each horizon row with CSV
            sku_csv = self.v3_df[self.v3_df["ItemCode"].astype(str) == sku].sort_values("Forecast_Month")
            for api_row, (_, csv_row) in zip(payload["horizon_forecast"], sku_csv.iterrows()):
                self.assertEqual(api_row["horizon"], csv_row["Horizon"])
                self.assertEqual(api_row["forecast_month"], csv_row["Forecast_Month"])
                self.assertAlmostEqual(api_row["forecast_qty"], round(float(csv_row["Forecast_Qty"]), 2), delta=0.01)
                self.assertEqual(api_row["champion_model"], csv_row["Champion_Model"])

    def test_05_version_isolated_dashboard(self):
        """Verify POST /api/forecast/dashboard responds correctly to version='v3' and 'production'."""
        sku = "600308"
        # Test production
        r_prod = requests.post(f"{BASE_URL}/api/forecast/dashboard", json={"item_code": sku, "version": "production"}, timeout=5)
        self.assertEqual(r_prod.status_code, 200)
        data_prod = r_prod.json()["data"]
        self.assertEqual(data_prod["forecast_version"], "PRODUCTION")
        self.assertEqual(data_prod["next_month_forecast"], 5851.3)
        
        # Test V3
        r_v3 = requests.post(f"{BASE_URL}/api/forecast/dashboard", json={"item_code": sku, "version": "v3"}, timeout=5)
        self.assertEqual(r_v3.status_code, 200)
        data_v3 = r_v3.json()["data"]
        self.assertEqual(data_v3["forecast_version"], "V3")
        self.assertEqual(data_v3["next_month_forecast"], 5486.89)
        self.assertEqual(data_v3["used_model"], "AI_MA6_BLEND_M1")

    def test_06_version_isolated_agency_dashboard(self):
        """Verify POST /api/forecast/agency_dashboard responds correctly to version='v3' and 'production'."""
        agency = "HEMAS PHARMA"
        # Test production
        r_prod = requests.post(f"{BASE_URL}/api/forecast/agency_dashboard", json={"agency": agency, "version": "production"}, timeout=5)
        self.assertEqual(r_prod.status_code, 200)
        data_prod = r_prod.json()["data"]
        self.assertEqual(data_prod["forecast_version"], "PRODUCTION")
        self.assertAlmostEqual(data_prod["next_month_forecast"], 3274271.78, delta=1.0)
        
        # Test V3
        r_v3 = requests.post(f"{BASE_URL}/api/forecast/agency_dashboard", json={"agency": agency, "version": "v3"}, timeout=5)
        self.assertEqual(r_v3.status_code, 200)
        data_v3 = r_v3.json()["data"]
        self.assertEqual(data_v3["forecast_version"], "V3")
        self.assertAlmostEqual(data_v3["next_month_forecast"], 3827502.47, delta=1.0)

    def test_07_missing_history_edge_case(self):
        """Verify SKU 612103 with missing history falls back cleanly to pure AI Champion."""
        url = f"{BASE_URL}/api/forecast/preview/v3/sku/612103"
        res = requests.get(url, timeout=5)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        m1 = data["horizon_forecast"][0]
        self.assertEqual(m1["horizon"], "M+1")
        self.assertEqual(m1["profile_status"], "MISSING_PROFILE")
        self.assertEqual(m1["champion_model"], "AI_CHAMPION_M1")
        self.assertEqual(m1["forecast_source"], "AI_CHAMPION_FALLBACK::HIST_0M")


if __name__ == "__main__":
    unittest.main()

