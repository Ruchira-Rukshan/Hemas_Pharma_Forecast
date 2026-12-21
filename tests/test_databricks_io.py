"""Databricks input/output layer, with a fake Spark."""
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from Forecast_Net import databricks_io as dio
from tests.fake_spark import FakeSpark

T = dio.DEFAULT_TABLES


def _tables(**over):
    t = {
        T["SALES"]: pd.DataFrame({"itemcode": [600001], "Opening_WH_Available_Qty": [5.0], "Snapshot_Month": ["202611"]}),
        T["ITEMS"]: pd.DataFrame({"ItemCode": [600001], "ItemName": ["A"], "AgencyCode": ["H"], "AgencyName": ["Hx"]}),
        T["GRN"]: pd.DataFrame({c: [1] for c in dio.RAW_SUPPLY["GRN"][1]}),
        T["TOBEGRN"]: pd.DataFrame({c: [1] for c in dio.RAW_SUPPLY["TOBEGRN"][1]}),
        T["OPEN_PO"]: pd.DataFrame({c: [1] for c in dio.RAW_SUPPLY["OPEN_PO"][1]}),
        "cat.sch.contract_po": pd.DataFrame({c: [1] for c in dio.RAW_SUPPLY["CONTRACT_PO"][1]}),
        T["LEAD_TIME"]: pd.DataFrame({"code": [600001], "PlanningPeriodInMonths": [3]}),
    }
    t.update(over)
    return t


class Inputs(unittest.TestCase):
    def names(self):
        return dict(T, CONTRACT_PO="cat.sch.contract_po")

    def test_materialize_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = dio.materialize_inputs(FakeSpark(_tables()), Path(tmp), self.names())
            d = Path(tmp)
            self.assertTrue((d / "sales_feed.parquet").exists())
            self.assertEqual(list(pd.read_parquet(d / "Master Data" / "item_master.parquet").columns),
                             ["Code", "Name", "AgencyCode", "AgencyName"])
            for f in ("PrimaryGRN.csv", "ToBeGRNs.csv", "OpenPurchaseOrders.csv", "ConractandCostingPurchaseOrder.csv"):
                self.assertTrue((d / "raw_supply" / f).exists(), f)
            self.assertTrue((d / "raw_supply" / "LeadTime.csv").exists())
            self.assertEqual(s["snapshot_month"], "202611")
            env = dio.env_for(d, d / "out", Path("/repo"))
            self.assertTrue(env["FORECAST_SALES_PATH"].endswith("sales_feed.parquet"))

    def test_lead_time_optional(self):
        with tempfile.TemporaryDirectory() as tmp:
            dio.materialize_inputs(FakeSpark(_tables()), Path(tmp), dict(self.names(), LEAD_TIME=""))
            self.assertFalse((Path(tmp) / "raw_supply" / "LeadTime.csv").exists())

    def test_contract_table_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "contract & costing"):
                dio.materialize_inputs(FakeSpark(_tables()), Path(tmp), dict(T, CONTRACT_PO=""))

    def test_defaults_name_every_input(self):
        self.assertTrue(all(dio.DEFAULT_TABLES[k] for k in dio.DEFAULT_TABLES))
        self.assertEqual(dio.DEFAULT_TABLES["CONTRACT_PO"], "pharma_test.frctest.forecast_contract_po")

    def test_old_sales_table_refused(self):
        bad = _tables(**{T["SALES"]: pd.DataFrame({"itemcode": [1]})})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "not a sales_forecast_input_v2"):
                dio.materialize_inputs(FakeSpark(bad), Path(tmp), self.names())

    def test_missing_column_named(self):
        bad = _tables(**{T["GRN"]: pd.DataFrame({"DocDate": [1]})})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "missing columns.*ItemCode"):
                dio.materialize_inputs(FakeSpark(bad), Path(tmp), self.names())

    def test_empty_table_refused(self):
        bad = _tables(**{T["ITEMS"]: pd.DataFrame({"ItemCode": []})})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "no rows"):
                dio.materialize_inputs(FakeSpark(bad), Path(tmp), self.names())


class SavedCopy(unittest.TestCase):
    """Contract POs come live from SQL Server; a saved copy keeps the job running when it is down."""
    SAVED = dio.DEFAULT_SAVED["CONTRACT_PO"]

    def names(self):
        return dict(T, CONTRACT_PO="cat.sch.contract_po")

    def test_good_read_refreshes_saved_copy(self):
        spark = FakeSpark(_tables())
        with tempfile.TemporaryDirectory() as tmp:
            s = dio.materialize_inputs(spark, Path(tmp), self.names())
        self.assertEqual(s["saved_copy_used"], {})
        self.assertIn("Saved_At_UTC", spark.tables[self.SAVED].columns)

    def test_connection_down_uses_saved_copy(self):
        spark = FakeSpark(_tables())
        with tempfile.TemporaryDirectory() as tmp:
            dio.materialize_inputs(spark, Path(tmp), self.names())          # month 1: saves a copy
        spark.broken.add("cat.sch.contract_po")                           # month 2: SQL Server down
        with tempfile.TemporaryDirectory() as tmp:
            s = dio.materialize_inputs(spark, Path(tmp), self.names())
            got = pd.read_csv(Path(tmp) / "raw_supply" / "ConractandCostingPurchaseOrder.csv")
        self.assertIn("CONTRACT_PO", s["saved_copy_used"])
        self.assertIn("FAILED_JDBC", s["saved_copy_used"]["CONTRACT_PO"]["error"])
        self.assertNotIn("Saved_At_UTC", got.columns)
        self.assertEqual(len(got), 1)

    def test_connection_down_and_no_copy_explains(self):
        spark = FakeSpark(_tables())
        spark.broken.add("cat.sch.contract_po")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "no saved copy"):
                dio.materialize_inputs(spark, Path(tmp), self.names())


class Outputs(unittest.TestCase):
    def test_clean_columns_and_types(self):
        df = pd.DataFrame({"Lost 6m (qty)": [1], "Next-Delivery": [None], "x": ["a"]})
        out = dio.for_spark(df)
        self.assertEqual(list(out.columns), ["Lost_6m_qty", "Next_Delivery", "x"])

    def test_write_outputs_replaces_run_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "production_202610_x"
            run.mkdir()
            pd.DataFrame({"ItemCode": [1, 2], "Forecast_Qty": [3.0, 4.0]}).to_csv(run / "f.csv", index=False)
            (run / "manifest.json").write_text(json.dumps({"origin": 202610, "forecast_file": "f.csv",
                                                           "completed_at_utc": "t"}))
            sh = Path(tmp) / "short.csv"
            pd.DataFrame({"ItemCode": [1], "Lost 6m": [9]}).to_csv(sh, index=False)
            spark = FakeSpark({})
            done = dio.write_outputs(spark, run, "s", sh, "mlf1")
            self.assertEqual(done, {"forecast": 2, "shortages": 1})
            saved = spark.saved["s.forecast_net_forecast"][0]
            self.assertEqual(set(saved.Run_Id), {"production_202610_x"})
            self.assertEqual(saved.MLflow_Run_Id.iloc[0], "mlf1")
            self.assertIn("Lost_6m", spark.saved["s.forecast_net_shortages"][0].columns)
            dio.write_outputs(spark, run, "s", sh)            # second run deletes its own rows first
            self.assertTrue(any("DELETE FROM s.forecast_net_forecast WHERE Run_Id = 'production_202610_x'" in q
                                for q in spark.sql_log))
            self.assertTrue(any("forecast_net_forecast_latest" in q for q in spark.sql_log))

    def test_write_scores_keyed_by_scored_run(self):
        spark = FakeSpark({})
        sc = pd.DataFrame({"run": ["production_202609_a", "production_202609_a"], "Horizon": ["M+1", "M+2"], "WAPE": [1, 2]})
        self.assertEqual(dio.write_scores(spark, sc, "s"), 2)
        self.assertEqual(set(spark.saved["s.forecast_net_scores"][0].Run_Id), {"production_202609_a"})


if __name__ == "__main__":
    unittest.main()
