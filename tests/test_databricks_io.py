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

    def test_serverless_metrics_do_not_break_parquet(self):
        spark = FakeSpark(_tables())
        spark.serverless = True
        with tempfile.TemporaryDirectory() as tmp:
            dio.materialize_inputs(spark, Path(tmp), self.names())
            self.assertTrue((Path(tmp) / "sales_feed.parquet").exists())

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

    def test_earlier_runs_written_without_touching_latest(self):
        from Forecast_Net import monthly_job
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ["production_202609_20261001T1_a", "production_202610_20261101T1_a",
                         "production_202610_20261228T2_b", "production_202611_20261228T3_c",
                         "production_202603_20260401T1_a"]:          # 8 months back: too old
                d = root / "production" / name
                d.mkdir(parents=True)
                pd.DataFrame({"ItemCode": [1], "Forecast_Qty": [5.0]}).to_csv(d / "f.csv", index=False)
                (d / "manifest.json").write_text(json.dumps({"origin": int(name.split("_")[1]),
                                                             "forecast_file": "f.csv"}))
            runs = monthly_job.earlier_runs(root, 202611)
            self.assertEqual([r.name for r in runs], ["production_202609_20261001T1_a",
                                                      "production_202610_20261228T2_b"])   # newest per origin
            spark = FakeSpark({})
            done = dio.write_earlier_forecasts(spark, runs, "s")
            self.assertEqual(done, {"production_202609_20261001T1_a": 1, "production_202610_20261228T2_b": 1})
            self.assertFalse(any("_latest" in q for q in spark.sql_log))
            self.assertEqual(set(pd.concat(spark.saved["s.forecast_net_forecast"]).Origin_YM), {202609, 202610})

    def test_write_scores_keyed_by_scored_run(self):
        spark = FakeSpark({})
        sc = pd.DataFrame({"run": ["production_202609_a", "production_202609_a"], "Horizon": ["M+1", "M+2"], "WAPE": [1, 2]})
        self.assertEqual(dio.write_scores(spark, sc, "s"), 2)
        self.assertEqual(set(spark.saved["s.forecast_net_scores"][0].Run_Id), {"production_202609_a"})


class MonthlyJobRules(unittest.TestCase):
    def test_cap_kept_while_test_month_is_latest(self):
        from Forecast_Net.monthly_job import effective_cap
        self.assertEqual(effective_cap("202610", "202611")[0], "202610")     # December 2026 run
        self.assertEqual(effective_cap("202610", None)[0], "202610")

    def test_cap_lifts_once_next_month_closes(self):
        from Forecast_Net.monthly_job import effective_cap
        self.assertEqual(effective_cap("202610", "202612")[0], "")           # January 2027 run
        self.assertEqual(effective_cap("202612", "202702")[0], "")           # across a year end
        self.assertEqual(effective_cap("", "202611")[0], "")

    def test_score_history_scores_recent_earlier_runs_only(self):
        from Forecast_Net.monthly_job import score_history
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for o in (202604, 202609, 202610, 202612):
                d = root / "production" / f"production_{o}_x"
                d.mkdir(parents=True)
                (d / "manifest.json").write_text("{}")
            calls = []

            class RF:
                @staticmethod
                def main(argv):
                    calls.append(int(argv[2]))
                    if int(argv[2]) == 202609:
                        raise SystemExit("none of the forecast months are closed yet")
                    pd.DataFrame({"run": [f"production_{argv[2]}_x"], "Horizon": ["M+1"], "WAPE": [1.0]}) \
                      .to_csv(root / "live_scores.csv", index=False)

            scores, done, skipped = score_history(RF, root, 202612)
            self.assertEqual(calls, [202609, 202610])        # 202604 is more than 6 months back
            self.assertEqual(done, [202610])
            self.assertIn(202609, skipped)
            self.assertEqual(set(scores.run), {"production_202610_x"})


class SecondRunInSameSession(unittest.TestCase):
    def test_reset_rereads_training_cap(self):
        import os
        from Forecast_Net import monthly_job
        old = os.environ.get("FORECAST_MAX_MONTH")
        try:
            os.environ["FORECAST_MAX_MONTH"] = "202610"
            monthly_job._fresh_imports()
            from Forecast_Net import data_prep  # noqa: F401  (first run imports config)
            os.environ["FORECAST_MAX_MONTH"] = ""
            monthly_job._fresh_imports()
            from Forecast_Net import config as C2, data_prep as D2
            self.assertEqual(C2.MAX_TRAIN_MONTH, 0)
            self.assertEqual(D2.C.MAX_TRAIN_MONTH, 0)
        finally:
            if old is None:
                os.environ.pop("FORECAST_MAX_MONTH", None)
            else:
                os.environ["FORECAST_MAX_MONTH"] = old
            monthly_job._fresh_imports()


class Workbook(unittest.TestCase):
    def test_save_workbook_via_local_copy(self):
        from openpyxl import Workbook as WB, load_workbook
        from Forecast_Net.io_utils import save_workbook
        wb = WB()
        wb.active["A1"] = "ok"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.xlsx"
            save_workbook(wb, p)
            save_workbook(wb, p)                       # overwriting a file from an earlier run
            self.assertEqual(load_workbook(p).active["A1"].value, "ok")


if __name__ == "__main__":
    unittest.main()
