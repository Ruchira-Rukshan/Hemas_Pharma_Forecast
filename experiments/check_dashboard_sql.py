"""Checks sql/dashboard_views.sql and every dashboard query against real local results.

DuckDB stands in for Databricks SQL (statements are translated with sqlglot). The tables are filled
from a local monthly-job run (experiments/local_job_check.py), written the same way the job writes
them to Delta (databricks_io.for_spark).

    python -m experiments.check_dashboard_sql <job_outputs_folder>
"""
import glob
import json
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd
import sqlglot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net.databricks_io import for_spark  # noqa: E402


def _gold(q: str) -> str:
    return q.replace("pharma_gold.default.", "pharma_gold.main.").replace('pharma_gold."default".', "pharma_gold.main.")


def tr(sql: str) -> str:
    return sqlglot.transpile(sql, read="databricks", write="duckdb")[0]


def _budget_and_price(dimitem: pd.DataFrame) -> dict:
    """Stand-ins for factprimarybudget / dimdistributorprice in their Databricks shape (ItemId keys,
    yyyyMMdd month ids), built from the local placeholder Budget.xlsx. Every price is written twice
    with different values, like a table with several price lists, to test that budget rows never double."""
    code_to_id = dict(zip(pd.to_numeric(dimitem.Code, errors="coerce"), dimitem.Id))
    code_to_name = dict(zip(pd.to_numeric(dimitem.Code, errors="coerce"), dimitem.Name))
    b = pd.read_excel(ROOT / "data" / "Master Data" / "Budget.xlsx")
    months = [c for c in b.columns if "-" in str(c)]
    long = b.melt(id_vars=["ItemCode", "BudgetPrice"], value_vars=months, var_name="m", value_name="Qty")
    long["DateId"] = pd.to_datetime(long.m, format="%b-%y").dt.strftime("%Y%m%d").astype(int)
    long["ItemId"] = long.ItemCode.map(code_to_id)
    long = long.dropna(subset=["ItemId"])
    # budget keyed by the item CODE (what factprimarybudget appears to use), with product names;
    # BUDGET_KEY=id switches to dimitem Id keys to test the other reading
    long["ItemName"] = long.ItemCode.map(code_to_name)
    budget = long.assign(Value=long.Qty * long.BudgetPrice,
                         ItemId=long.ItemId if os.environ.get("BUDGET_KEY") == "id" else long.ItemCode)
    budget = budget[["DateId", "ItemId", "ItemName", "Qty", "Value"]]
    price = long[["ItemId", "DateId"]].rename(columns={"DateId": "MonthId"}).assign(UnitPrice=120.0)
    price = pd.concat([price, price.assign(UnitPrice=100.0)], ignore_index=True)
    return {"fact.factprimarybudget": budget, "dimension.dimdistributorprice": price}


def main(out):
    out = Path(out)
    con = duckdb.connect()
    con.execute("ATTACH ':memory:' AS pharma_test")
    con.execute("CREATE SCHEMA pharma_test.frctest")
    con.execute("ATTACH ':memory:' AS pharma_gold")
    con.execute("CREATE SCHEMA pharma_gold.fact")
    con.execute("CREATE SCHEMA pharma_gold.dimension")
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
    runs = []                                   # every run: forecast_net_forecast keeps them all
    for r in sorted(glob.glob(str(out / "production" / "production_*_2*"))):
        mr = json.loads((Path(r) / "manifest.json").read_text())
        runs.append(pd.read_csv(Path(r) / mr["forecast_file"]).assign(
            Run_Id=Path(r).name, Origin_YM=mr["origin"], Created_At_UTC=mr.get("completed_at_utc"), MLflow_Run_Id=None))
    tables["forecast_net_forecast"] = pd.concat(runs, ignore_index=True)
    gold = {
        "fact.factuploadforecast": pd.read_excel(ROOT / "data" / "dw_exports" / "factuploadforecast.xlsx"),
        "main.dimitem": pd.read_excel(ROOT / "data" / "dw_exports" / "dimitem.xlsx", usecols=["Id", "Code", "Name"]),
    }
    gold.update(_budget_and_price(gold["main.dimitem"]))
    for name, df in list(tables.items()) + [(f"@{k}", v) for k, v in gold.items()]:
        df = for_spark(df)
        con.register("tmp_df", df)
        target = f"pharma_gold.{name[1:]}" if name.startswith("@") else f"pharma_test.frctest.{name}"
        con.execute(f"CREATE TABLE {target} AS SELECT * FROM tmp_df")
        con.unregister("tmp_df")

    stmts = [s for s in sqlglot.parse((ROOT / "sql" / "dashboard_views.sql").read_text(), read="databricks") if s]
    for s in stmts:
        q = _gold(s.sql(dialect="duckdb"))
        r = con.execute(q)
        if isinstance(s, sqlglot.exp.Select) or isinstance(s, sqlglot.exp.Union):
            print(r.df().to_string(index=False))
    print("views: OK")

    dash = json.loads((ROOT / "databricks" / "dashboards" / "forecast_net.lvdash.json").read_text())
    ds = {d["name"]: "".join(d["queryLines"]) for d in dash["datasets"]}
    for name, q in ds.items():
        n = len(con.execute(tr(q)).df())
        print(f"dataset {name}: {n} rows")
        if name.startswith("acc") and os.environ.get("SHOW_ACC"):
            print(con.execute(tr(q)).df().drop(columns=["Run_Id", "Actuals_Source", "Forecast_Month"], errors="ignore").to_string(index=False))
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
