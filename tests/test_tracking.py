"""MLflow tracking: metric names, switch-off, failure isolation, model logging."""
import os
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from Forecast_Net import tracking


class Metrics(unittest.TestCase):
    def test_score_table_to_metrics(self):
        sc = pd.DataFrame({"Horizon": ["M+1", "M+1", "M+2"], "Method": ["Forecast", "MA3", "Forecast (active SKUs)"],
                           "WAPE": [22.5, 26.1, 28.0], "Bias": [-4.0, 1.0, np.nan]})
        m = tracking.scores_to_metrics(sc)
        self.assertEqual(m["wape_M1"], 22.5)
        self.assertEqual(m["wape_M1_MA3"], 26.1)
        self.assertEqual(m["bias_M1"], -4.0)
        self.assertEqual(m["wape_M2_active_SKUs"], 28.0)
        self.assertNotIn("bias_M2_active_SKUs", m)


class Behaviour(unittest.TestCase):
    def test_switched_off(self):
        with mock.patch.dict(os.environ, {"FORECAST_MLFLOW": "0"}):
            self.assertFalse(tracking.enabled())
            self.assertIsNone(tracking.log_run("final", Path("."), {}))

    def test_failure_does_not_stop_forecast(self):
        with mock.patch.object(tracking, "_setup", side_effect=RuntimeError("server down")), \
             mock.patch.dict(os.environ, {"FORECAST_MLFLOW": "1", "FORECAST_MLFLOW_STRICT": "0"}):
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                self.assertIsNone(tracking.log_run("final", Path("."), {}))
            self.assertTrue(any("server down" in str(x.message) for x in w))

    def test_strict_mode_raises(self):
        with mock.patch.object(tracking, "_setup", side_effect=RuntimeError("server down")), \
             mock.patch.dict(os.environ, {"FORECAST_MLFLOW": "1", "FORECAST_MLFLOW_STRICT": "1"}):
            with self.assertRaises(RuntimeError):
                tracking.log_run("final", Path("."), {})


@unittest.skipUnless(tracking.enabled(), "mlflow not installed")
class LogsToMlflow(unittest.TestCase):
    def test_run_params_metrics_artifacts_model(self):
        import lightgbm as lgb
        import mlflow
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp) / "production_202610_test"
            run_dir.mkdir()
            (run_dir / "forecast.csv").write_text("ItemCode,Forecast_Qty\n1,10\n")
            x = pd.DataFrame({"a": np.arange(60.0), "b": np.arange(60.0) % 7})
            booster = lgb.train({"verbose": -1, "min_data_in_leaf": 5}, lgb.Dataset(x, x.a * 2), num_boost_round=5)
            man = {"mode": "production", "origin": 202610, "target_col": "Net_Sales_Qty",
                   "selected_config": {"config_name": "lgbm_a", "config": {"learning_rate": 0.03,
                                       "extra_features": ["wh_end_r", "db_end_r"]}, "blend": {"1": 1.0}},
                   "data": {"cutoff": 202610, "sales_sha256": "abc"}}
            env = {"MLFLOW_TRACKING_URI": f"sqlite:///{Path(tmp).as_posix()}/t.db",
                   "FORECAST_MLFLOW_EXPERIMENT": "test_exp", "FORECAST_MLFLOW": "1"}
            with mock.patch.dict(os.environ, env):
                rid = tracking.log_run("production", run_dir, man, {"wape_M1": 22.5}, models={1: (booster, ["a", "b"])})
                self.assertIsNotNone(rid)
                r = mlflow.get_run(rid)
                self.assertEqual(r.data.params["cfg_extra_features"], "wh_end_r,db_end_r")
                self.assertEqual(r.data.params["blend_M1"], "1.0")
                self.assertEqual(r.data.metrics["wape_M1"], 22.5)
                self.assertEqual(r.data.tags["kind"], "production")
                files = {f.path for f in mlflow.MlflowClient().list_artifacts(rid, "run")}
                self.assertIn("run/forecast.csv", files)
                logged = mlflow.search_logged_models(experiment_ids=[r.info.experiment_id], output_format="list")
                self.assertTrue(any(lm.name == "model_M1" for lm in logged))
                self.assertTrue(r.info.artifact_uri.startswith(Path(tmp).resolve().as_uri()))   # not ./mlruns
            mlflow.set_tracking_uri(None)


if __name__ == "__main__":
    unittest.main()
