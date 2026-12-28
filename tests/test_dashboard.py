"""The AI/BI dashboard file is in sync with its generator and internally consistent."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_dashboard  # noqa: E402


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.d = json.loads(build_dashboard.OUT.read_text(encoding="utf-8"))

    def test_file_matches_generator(self):
        self.assertEqual(self.d, build_dashboard.build(), "run: python tools/build_dashboard.py")

    def test_widgets_use_known_datasets_and_fit_the_grid(self):
        names = {x["name"] for x in self.d["datasets"]}
        seen = set()
        for p in self.d["pages"]:
            cells = set()
            for it in p["layout"]:
                w, pos = it["widget"], it["position"]
                self.assertNotIn(w["name"], seen)
                seen.add(w["name"])
                self.assertLessEqual(pos["x"] + pos["width"], 6)
                for q in w.get("queries", []):
                    self.assertIn(q["query"]["datasetName"], names)
                for x in range(pos["x"], pos["x"] + pos["width"]):
                    for y in range(pos["y"], pos["y"] + pos["height"]):
                        self.assertNotIn((x, y), cells, f"overlap on page {p['name']}")
                        cells.add((x, y))

    def test_datasets_read_dashboard_views(self):
        for x in self.d["datasets"]:
            self.assertIn("pharma_test.frctest.dash_", "".join(x["queryLines"]))


    def test_widget_fields_are_plain_aggregates(self):
        """The dashboard editor shows 'Select fields to visualize' for CASE / COUNT_IF in a widget."""
        for p in self.d["pages"]:
            for it in p["layout"]:
                for q in it["widget"].get("queries", []):
                    for f in q["query"]["fields"]:
                        e = f["expression"].upper()
                        if "ASSOCIATIVE_FILTER" in e:
                            continue
                        self.assertNotIn("CASE", e, (p["name"], f))
                        self.assertNotIn("COUNT_IF", e, (p["name"], f))

    def test_forecast_page_compares_system_and_sales_team(self):
        pages = {p["name"]: p for p in self.d["pages"]}
        self.assertIn("forecast_table", pages)
        cols = [c["fieldName"] for it in pages["forecast_table"]["layout"]
                if it["widget"].get("spec", {}).get("widgetType") == "table"
                for c in it["widget"]["spec"]["encodings"]["columns"]]
        for c in ["Last_Actual", "Last_Sys_Forecast", "Last_Team_Forecast", "Next_Sys_Forecast", "Next_Team_Forecast"]:
            self.assertIn(c, cols)


if __name__ == "__main__":
    unittest.main()
