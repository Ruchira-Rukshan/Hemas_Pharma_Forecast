"""Checks sql/dashboard_views.sql and every dashboard query against real local results.

DuckDB stands in for Databricks SQL (statements are translated with sqlglot). The tables are filled
from a local monthly-job run (experiments/local_job_check.py), written the same way the job writes
them to Delta (databricks_io.for_spark).

    python -m experiments.check_dashboard_sql <job_outputs_folder>
"""
import glob
import json
import sys
from pathlib import Path

import duckdb
import pandas as pd
import sqlglot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net.databricks_io import for_spark  # noqa: E402


def tr(sql: str) -> str:
    return sqlglot.transpile(sql, read="databricks", write="duckdb")[0]


def main(out):
    out = Path(out)
    con = duckdb.connect()
    con.execute("ATTACH ':memory:' AS pharma_test")
    con.execute("CREATE SCHEMA pharma_test.frctest")
    run = sorted(glob.glob(str(out / "production" / "production_*_2*")))[-1]
    man = json.loads((Path(run) / "manifest.json").read_text())
    stamp = dict(Run_Id=Path(run).name, Origin_YM=man["origin"], Created_At_UTC=man.get("completed_at_utc"),
                 MLflow_Run_Id=None)
    tables = {
        "forecast_net_forecast_latest": pd.read_csv(Path(run) / man["forecast_file"]).assign(**stamp),
        "forecast_net_shortages_latest": pd.read_csv(sorted(glob.glob(str(out / "exceptions" / "*.csv")))[-1]).assign(**stamp),
        "forecast_net_scores": pd.read_csv(out / "live_scores.csv").rename(columns={"run": "Run_Id"}),
        "sales_forecast_input_latest": pd.read_parquet(ROOT / "data" / "dw_exports" / "sales_forecast_input_v2_preview.parquet"),
        "forecast_item_master": pd.read_excel(ROOT / "data" / "Master Data" / "Agency map.xlsx")
                                  .rename(columns={"Code": "ItemCode", "Name": "ItemName"}).assign(Category=None),
    }
    for name, df in tables.items():
        df = for_spark(df)
        con.register("tmp_df", df)
        con.execute(f"CREATE TABLE pharma_test.frctest.{name} AS SELECT * FROM tmp_df")
        con.unregister("tmp_df")

    stmts = [s for s in sqlglot.parse((ROOT / "sql" / "dashboard_views.sql").read_text(), read="databricks") if s]
    for s in stmts:
        q = s.sql(dialect="duckdb")
        r = con.execute(q)
        if isinstance(s, sqlglot.exp.Select) or isinstance(s, sqlglot.exp.Union):
            print(r.df().to_string(index=False))
    print("views: OK")

    dash = json.loads((ROOT / "databricks" / "dashboards" / "forecast_net.lvdash.json").read_text())
    ds = {d["name"]: "".join(d["queryLines"]) for d in dash["datasets"]}
    for name, q in ds.items():
        n = len(con.execute(tr(q)).df())
        print(f"dataset {name}: {n} rows")
        assert n > 0, name
    checked = 0
    for p in dash["pages"]:
        for item in p["layout"]:
            w = item["widget"]
            for qd in w.get("queries", []):
                qq = qd["query"]
                fields = [f for f in qq["fields"] if "associative_filter" not in f["expression"]]
                sel = ", ".join(f'{f["expression"]} AS `{f["name"]}`' for f in fields)
                aggs = ("SUM(", "COUNT", "AVG(", "MAX(", "MIN(")
                groups = [f["expression"] for f in fields if not f["expression"].upper().startswith(aggs)]
                sql = f"SELECT {sel} FROM ({ds[qq['datasetName']]}) AS d"
                if not qq["disaggregated"] and groups and len(groups) < len(fields):
                    sql += " GROUP BY " + ", ".join(groups)
                res = con.execute(tr(sql)).df()
                assert len(res) > 0, (p["name"], w["name"])
                checked += 1
    print(f"widget queries: {checked} OK")


if __name__ == "__main__":
    main(sys.argv[1])
