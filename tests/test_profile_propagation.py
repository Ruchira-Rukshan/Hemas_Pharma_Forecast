import unittest
import pandas as pd
import numpy as np
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from engines.horizon_forecast_engine import build_horizon_forecast_table, _get_sku_profile

class TestProfilePropagation(unittest.TestCase):
    def setUp(self):
        # Create synthetic history for 2 SKUs
        self.history_df = pd.DataFrame([
            {"ItemCode": "SKU_PROMO", "Year": 2026, "MonthNo": 5, "Secondary_Sales_Qty": 100},
            {"ItemCode": "SKU_PROMO", "Year": 2026, "MonthNo": 6, "Secondary_Sales_Qty": 120},
            {"ItemCode": "SKU_PROMO", "Year": 2026, "MonthNo": 7, "Secondary_Sales_Qty": 110},
            {"ItemCode": "SKU_STABLE", "Year": 2026, "MonthNo": 5, "Secondary_Sales_Qty": 50},
            {"ItemCode": "SKU_STABLE", "Year": 2026, "MonthNo": 6, "Secondary_Sales_Qty": 52},
            {"ItemCode": "SKU_STABLE", "Year": 2026, "MonthNo": 7, "Secondary_Sales_Qty": 49},
        ])

    def test_missing_profile_detected(self):
        # Pass raw forecast_df without profile metadata
        raw_forecast_df = pd.DataFrame([
            {"ItemCode": "SKU_PROMO", "Forecast_Month": "2026-08", "Forecast_Qty": 115.0}
        ])
        horizon_df = build_horizon_forecast_table(raw_forecast_df, history_df=self.history_df)
        
        self.assertEqual(len(horizon_df), 6)
        # Must NOT silently assign STABLE
        self.assertEqual(horizon_df["Behavior_Type"].iloc[0], "UNKNOWN")
        self.assertEqual(horizon_df["Profile_Status"].iloc[0], "MISSING_PROFILE")
        self.assertTrue("FALLBACK" in horizon_df["Forecast_Source"].iloc[1])

    def test_validated_profile_propagation(self):
        # Pass forecast_df WITH profile metadata
        validated_forecast_df = pd.DataFrame([
            {
                "ItemCode": "SKU_PROMO",
                "Forecast_Month": "2026-08",
                "Forecast_Qty": 115.0,
                "Behavior_Type": "PROMO_DRIVEN",
                "Demand_State": "MATURE",
                "Promo_Profile": "HEAVY",
                "Recurring_Bonus_SKU": 1,
                "Bonus_Cycle_Length": 3
            },
            {
                "ItemCode": "SKU_STABLE",
                "Forecast_Month": "2026-08",
                "Forecast_Qty": 50.0,
                "Behavior_Type": "STABLE",
                "Demand_State": "MATURE",
                "Promo_Profile": "NORMAL",
                "Recurring_Bonus_SKU": 0,
                "Bonus_Cycle_Length": 0
            }
        ])
        
        horizon_df = build_horizon_forecast_table(validated_forecast_df, history_df=self.history_df)
        
        self.assertEqual(len(horizon_df), 12) # 2 SKUs x 6 months
        
        # SKU_PROMO checks
        promo_rows = horizon_df[horizon_df["ItemCode"] == "SKU_PROMO"]
        self.assertTrue((promo_rows["Behavior_Type"] == "PROMO_DRIVEN").all())
        self.assertTrue((promo_rows["Profile_Status"] == "VALIDATED").all())
        
        # M+1 preserves AI_CHAMPION_M1
        m1_promo = promo_rows[promo_rows["Horizon"] == "M+1"].iloc[0]
        self.assertEqual(m1_promo["Champion_Model"], "AI_CHAMPION_M1")
        
        # M+2 to M+6 for PROMO_DRIVEN should route to validated hybrid/damped models
        m2_m6_promo = promo_rows[promo_rows["Horizon"] != "M+1"]
        self.assertTrue((m2_m6_promo["Champion_Model"].str.contains("DAMPED|PROMO")).all())
        
        # SKU_STABLE checks
        stable_rows = horizon_df[horizon_df["ItemCode"] == "SKU_STABLE"]
        self.assertTrue((stable_rows["Behavior_Type"] == "STABLE").all())
        self.assertTrue((stable_rows["Profile_Status"] == "VALIDATED").all())
        # STABLE M+2 should route to HYBRID_EMA3_DAMPED_M2
        m2_stable = stable_rows[stable_rows["Horizon"] == "M+2"].iloc[0]
        self.assertEqual(m2_stable["Champion_Model"], "HYBRID_EMA3_DAMPED_M2")

if __name__ == "__main__":
    unittest.main()
