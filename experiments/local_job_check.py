"""Run the full Databricks monthly job locally, with local data served as fake Unity Catalog tables.

Proves the job wiring end to end before Databricks: read tables -> supply -> production -> score ->
shortages -> Delta writes. Uses the v2 PREVIEW feed (experiments/build_v2_preview.py) as the sales table.

    python -m experiments.local_job_check <work_dir>
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Forecast_Net import databricks_io as dio  # noqa: E402
from Forecast_Net import monthly_job  # noqa: E402
from tests.fake_spark import FakeSpark  # noqa: E402


def main(work):
    work = Path(work)
    raw = ROOT / "data" / "raw_supply"
    rd = lambda f: pd.read_csv(raw / f, low_memory=False, encoding="utf-8-sig")
    am = pd.read_excel(ROOT / "data" / "Master Data" / "Agency map.xlsx")
    T = dio.DEFAULT_TABLES
    tables = {
        T["SALES"]: pd.read_parquet(ROOT / "data" / "dw_exports" / "sales_forecast_input_v2_preview.parquet").assign(Snapshot_Month="202611"),
        T["FOCUS"]: pd.read_excel(ROOT / "data" / "Master Data" / "FocusItemCodes.xlsx").rename(columns={"Code": "ItemCode"}),
        T["ITEMS"]: am.rename(columns={"Code": "ItemCode", "Name": "ItemName"}),
        T["GRN"]: rd("PrimaryGRN.csv"), T["TOBEGRN"]: rd("ToBeGRNs.csv"), T["OPEN_PO"]: rd("OpenPurchaseOrders.csv"),
        "local.contract_po": rd("ConractandCostingPurchaseOrder.csv"), "local.lead_time": rd("LeadTime.csv"),
    }
    spark = FakeSpark(tables)
    rep = monthly_job.run(spark, ROOT, work / "outputs", "test_schema", contract_po_table="local.contract_po",
                          lead_time_table="local.lead_time", data_dir=work / "inputs")
    print("\nDelta tables written:", {k: sum(len(x) for x in v) for k, v in spark.saved.items()})
    print("SQL:", [q[:70] for q in spark.sql_log])
    (work / "report.json").write_text(json.dumps(rep, indent=2, default=str))


if __name__ == "__main__":
    main(sys.argv[1])
