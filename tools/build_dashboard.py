"""Builds databricks/dashboards/forecast_net.lvdash.json, the Forecast_Net AI/BI dashboard.

    python tools/build_dashboard.py

Pages: Overview, Forecast (one row per product, system vs sales team), Product forecast, Shortages, Accuracy. Every dataset reads a view from
sql/dashboard_views.sql, so the dashboard always shows the latest monthly run.
Edit this script (not the JSON) and re-run it to change the dashboard.

Widget fields use plain aggregates only (SUM / COUNT / MAX of a column): the dashboard editor
cannot read CASE or COUNT_IF inside a widget, so any row filter lives in the dataset query.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "databricks" / "dashboards" / "forecast_net.lvdash.json"
S = "pharma_test.frctest"

DATASETS = {
    "forecast": ("Forecast (latest run)", f"SELECT * FROM {S}.dash_forecast"),
    "forecast_m1": ("Next month forecast", f"SELECT * FROM {S}.dash_forecast WHERE Horizon = 'M+1'"),
    "fct": ("Forecast table (system vs sales team)", f"SELECT * FROM {S}.dash_forecast_table"),
    "fct_score": ("Last month error: system vs sales team", f"""SELECT
  round(100 * sum(abs(Last_Sys_Forecast - Last_Actual)) / sum(Last_Actual), 1)  AS Sys_WAPE,
  round(100 * sum(abs(Last_Team_Forecast - Last_Actual)) / sum(Last_Actual), 1) AS Team_WAPE,
  greatest(0, round(100 - 100 * sum(abs(Last_Sys_Forecast - Last_Actual)) / sum(Last_Actual), 1))  AS Sys_Accuracy,
  greatest(0, round(100 - 100 * sum(abs(Last_Team_Forecast - Last_Actual)) / sum(Last_Actual), 1)) AS Team_Accuracy,
  count(*)                                                                     AS Products
FROM {S}.dash_forecast_table
WHERE Last_Actual > 0 AND Last_Sys_Forecast IS NOT NULL AND Last_Team_Forecast IS NOT NULL"""),
    "avf": ("Actual vs forecast", f"SELECT * FROM {S}.dash_actual_vs_forecast"),
    "fct_budget": ("Budget achievement", f"""SELECT
  round(100 * sum(Last_Actual) / sum(Last_Budget), 1)  AS Achievement_Pct,
  round(100 * sum(FYTD_Actual) / sum(FY_Budget), 1)    AS FY_Progress_Pct
FROM {S}.dash_forecast_table
WHERE Last_Budget > 0 AND FY_Budget > 0"""),
    "short": ("Shortages (latest run)", f"SELECT * FROM {S}.dash_shortages"),
    "short_urgent": ("Urgent shortages", f"SELECT * FROM {S}.dash_shortages WHERE Priority = 1"),
    "short_risk": ("Shortages, priority 1-4", f"SELECT * FROM {S}.dash_shortages WHERE Priority <= 4"),
    "acc": ("Accuracy (all scores)", f"SELECT * FROM {S}.dash_accuracy"),
    "acc_overall": ("Accuracy by month: system vs 3-month average (1 month ahead)", f"""SELECT *
FROM {S}.dash_accuracy
WHERE Horizon = 'M+1' AND Compare_Type = 'Overall'"""),
    "acc_groups": ("Accuracy by product group (latest month, 1 month ahead)", f"""SELECT *
FROM {S}.dash_accuracy
WHERE Horizon = 'M+1' AND Compare_Type = 'Product group'
  AND Forecast_Month = (SELECT max(Forecast_Month) FROM {S}.dash_accuracy WHERE Horizon = 'M+1')"""),
    "acc_latest": ("Latest month accuracy (1 month ahead)", f"""SELECT
  max(CASE WHEN Method = 'Forecast (model)' THEN Accuracy END)                           AS Sys_Accuracy,
  max(CASE WHEN Method = '3-month average' THEN Accuracy END)                            AS MA3_Accuracy,
  max(CASE WHEN Method = 'Forecast (model)' THEN Accuracy END)
    - max(CASE WHEN Method = '3-month average' THEN Accuracy END)                        AS Gain,
  max(CASE WHEN Method = 'Forecast (model)' THEN WAPE END)                               AS WAPE,
  max(CASE WHEN Method = 'Forecast (model)' THEN Bias END)                               AS Bias,
  max(CASE WHEN Method = 'Forecast (model)' THEN SKUs END)                               AS SKUs,
  max(Month_Label)                                                                       AS Month_Label
FROM {S}.dash_accuracy
WHERE Horizon = 'M+1'
  AND Forecast_Month = (SELECT max(Forecast_Month) FROM {S}.dash_accuracy WHERE Horizon = 'M+1')"""),
}

_n = [0]


def _id(prefix):
    _n[0] += 1
    return f"{prefix}_{_n[0]:03d}"


def field(name, expr=None):
    return {"name": name, "expression": expr or f"`{name}`"}


def query(ds, fields, disaggregated=False, name="main_query"):
    return {"name": name, "query": {"datasetName": ds, "fields": fields, "disaggregated": disaggregated}}


def frame(title, description=None):
    f = {"showTitle": True, "title": title}
    if description:
        f["showDescription"] = True
        f["description"] = description
    return f


def counter(ds, expr_name, expr, title, description=None):
    return {"name": _id("counter"),
            "queries": [query(ds, [field(expr_name, expr)])],
            "spec": {"version": 2, "widgetType": "counter",
                     "encodings": {"value": {"fieldName": expr_name, "displayName": title}},
                     "frame": frame(title, description)}}


def line(ds, x, y_name, y_expr, color, title, description=None):
    xn = f"monthly({x})"
    return {"name": _id("line"),
            "queries": [query(ds, [field(xn, f'DATE_TRUNC("MONTH", `{x}`)'), field(y_name, y_expr), field(color)])],
            "spec": {"version": 3, "widgetType": "line",
                     "encodings": {"x": {"fieldName": xn, "scale": {"type": "temporal"}, "displayName": "Month"},
                                   "y": {"fieldName": y_name, "scale": {"type": "quantitative"}, "displayName": y_name},
                                   "color": {"fieldName": color, "scale": {"type": "categorical"}, "displayName": color}},
                     "frame": frame(title, description)}}


def bar(ds, x, y_name, y_expr, title, description=None, sort_desc=True, color=None):
    fields = [field(x), field(y_name, y_expr)] + ([field(color)] if color else [])
    enc = {"x": {"fieldName": x, "scale": {"type": "categorical",
                                           **({"sort": {"by": "y-reversed"}} if sort_desc else {})},
                 "displayName": x},
           "y": {"fieldName": y_name, "scale": {"type": "quantitative"}, "displayName": y_name}}
    spec = {"version": 3, "widgetType": "bar", "encodings": enc, "frame": frame(title, description)}
    if color:
        enc["color"] = {"fieldName": color, "scale": {"type": "categorical"}, "displayName": color}
        spec["mark"] = {"layout": "group"}
    return {"name": _id("bar"), "queries": [query(ds, fields)], "spec": spec}


_TYPES = {"int": ("integer", "number", "right"), "num": ("float", "number", "right"),
          "pct": ("float", "number", "right"),
          "str": ("string", "string", "left"), "date": ("date", "datetime", "left")}


def table(ds, cols, title, description=None):
    """cols: list of (fieldName, displayName, kind) with kind in int / num / str / date."""
    columns = []
    for i, (f, disp, kind) in enumerate(cols):
        typ, display_as, align = _TYPES[kind]
        c = {"fieldName": f, "booleanValues": ["false", "true"], "imageUrlTemplate": "{{ @ }}",
             "imageTitleTemplate": "{{ @ }}", "imageWidth": "", "imageHeight": "", "linkUrlTemplate": "{{ @ }}",
             "linkTextTemplate": "{{ @ }}", "linkTitleTemplate": "{{ @ }}", "linkOpenInNewTab": True,
             "type": typ, "displayAs": display_as, "visible": True, "order": 100000 + i, "title": f,
             "allowSearch": kind == "str", "alignContent": align, "allowHTML": False, "highlightLinks": False,
             "useMonospaceFont": False, "preserveWhitespace": False, "displayName": disp}
        if kind == "num":
            c["numberFormat"] = "#,##0"
        if kind == "pct":
            c["numberFormat"] = "#,##0.0"
        if kind == "date":
            c["dateTimeFormat"] = "YYYY-MM"
        columns.append(c)
    return {"name": _id("table"),
            "queries": [query(ds, [field(f) for f, _, _ in cols], disaggregated=True)],
            "spec": {"version": 1, "widgetType": "table",
                     "encodings": {"columns": columns},
                     "invisibleColumns": [], "allowHTMLByDefault": False, "itemsPerPage": 25,
                     "paginationSize": "default", "condensed": True, "withRowNumber": False,
                     "frame": frame(title, description)}}


def select_filter(col, title, datasets, multi=True):
    """A filter that applies to every listed dataset having column `col`."""
    queries, fields = [], []
    for ds in datasets:
        qn = f"filter_{ds}_{col}"
        queries.append(query(ds, [field(col), field(f"{col}_associativity",
                                                      "COUNT_IF(`associative_filter_predicate_group`)")], name=qn))
        fields.append({"fieldName": col, "displayName": title, "queryName": qn})
    return {"name": _id("filter"),
            "queries": queries,
            "spec": {"version": 2, "widgetType": "filter-multi-select" if multi else "filter-single-select",
                     "encodings": {"fields": fields},
                     "frame": frame(title)}}


def text(md):
    return {"name": _id("text"), "multilineTextboxSpec": {"lines": [md]}}


def place(widget, x, y, w, h):
    return {"widget": widget, "position": {"x": x, "y": y, "width": w, "height": h}}


def page(name, title, layout):
    return {"name": name, "displayName": title, "layout": layout, "pageType": "PAGE_TYPE_CANVAS"}


def build() -> dict:
    _n[0] = 0
    overview = page("overview", "Overview", [
        place(text("## Hemas pharma demand forecast\nNet sales forecast for the next 6 months, the products "
                   "likely to run short, and how accurate earlier forecasts were. Updated after each monthly run."),
              0, 0, 6, 2),
        place(counter("forecast", "products", "COUNT(DISTINCT `ItemCode`)", "Products forecast"), 0, 2, 2, 3),
        place(counter("forecast_m1", "next_month_units", "SUM(`Forecast_Qty`)",
                      "Next month forecast (units)"), 2, 2, 2, 3),
        place(counter("short_urgent", "urgent", "COUNT(DISTINCT `ItemCode`)", "Urgent shortages",
                      "Products short soon with nothing on order"), 4, 2, 2, 3),
        place(line("avf", "Month", "Units", "SUM(`Qty`)", "Series", "Total net sales: actual and forecast",
                   "All forecast products. Forecast months start after the last closed month."), 0, 5, 4, 7),
        place(counter("acc_latest", "accuracy", "MAX(`Sys_Accuracy`)", "Last month's forecast accuracy %",
                      "100 - average error of last month's forecast, weighted by sales. Higher is better."), 4, 5, 2, 3),
        place(counter("acc_latest", "bias", "MAX(`Bias`)", "Bias %",
                      "Negative = forecast below actual sales."), 4, 8, 2, 4),
        place(bar("forecast_m1", "AgencyName", "Units", "SUM(`Forecast_Qty`)",
                  "Next month forecast by agency"), 0, 12, 6, 7),
    ])
    fc_table = page("forecast_table", "Forecast", [
        place(select_filter("AgencyName", "Agency", ["fct"]), 0, 0, 2, 2),
        place(select_filter("ItemName", "Product", ["fct"]), 2, 0, 2, 2),
        place(select_filter("Forecast_Note", "Status", ["fct"]), 4, 0, 2, 2),
        place(counter("fct", "next_sys", "SUM(`Next_Sys_Forecast`)", "Next month: system forecast (units)"),
              0, 2, 2, 3),
        place(counter("fct", "next_team", "SUM(`Next_Team_Forecast`)", "Next month: sales team forecast (units)"),
              2, 2, 2, 3),
        place(counter("fct", "last_actual", "SUM(`Last_Actual`)", "Last month: actual sales (units)"), 4, 2, 2, 3),
        place(counter("fct_score", "sys_wape", "MAX(`Sys_WAPE`)", "Last month error: system (WAPE %)",
                      "All products with both forecasts. Lower is better."), 0, 5, 2, 3),
        place(counter("fct_score", "team_wape", "MAX(`Team_WAPE`)", "Last month error: sales team (WAPE %)",
                      "Same products, sales team's latest saved forecast."), 2, 5, 2, 3),
        place(counter("fct_score", "compared", "MAX(`Products`)", "Products compared"), 4, 5, 2, 3),
        place(counter("fct", "next_budget", "SUM(`Next_Budget`)", "Next month: budget (units)"), 0, 8, 2, 3),
        place(counter("fct_budget", "achievement", "MAX(`Achievement_Pct`)", "Last month: actual vs budget %",
                      "All products with a budget."), 2, 8, 2, 3),
        place(counter("fct_budget", "fy_progress", "MAX(`FY_Progress_Pct`)", "Financial year so far: actual / annual budget %",
                      "April to last closed month."), 4, 8, 2, 3),
        place(table("fct", [
            ("AgencyName", "Agency", "str"), ("ItemCode", "Item", "int"), ("ItemName", "Product", "str"),
            ("Forecast_Note", "Status", "str"), ("Last_Month", "Last month", "date"), ("Last_Actual", "Actual", "num"),
            ("Last_Sys_Forecast", "System forecast", "num"), ("Last_Team_Forecast", "Sales team forecast", "num"),
            ("Sys_vs_Actual_Pct", "System vs actual %", "pct"), ("Team_vs_Actual_Pct", "Sales team vs actual %", "pct"),
            ("Closer_To_Actual", "Closer", "str"),
            ("Last_Budget", "Budget", "num"), ("Achievement_Pct", "Actual vs budget %", "pct"),
            ("Next_Month", "Next month", "date"), ("Next_Sys_Forecast", "System forecast (next)", "num"),
            ("Next_Low_80", "Low (80%)", "num"), ("Next_High_80", "High (80%)", "num"),
            ("Next_Team_Forecast", "Sales team forecast (next)", "num"), ("Sys_vs_Team_Pct", "System vs sales team %", "pct"),
            ("Next_Budget", "Budget (next)", "num"), ("Sys_vs_Budget_Pct", "System vs budget %", "pct"),
            ("Team_vs_Budget_Pct", "Sales team vs budget %", "pct"),
            ("Unit_Price", "Distributor price (LKR)", "pct"), ("Next_Sys_Value", "System forecast (LKR)", "num"),
            ("Next_Team_Value", "Sales team forecast (LKR)", "num"), ("Next_Budget_Value", "Budget (LKR)", "num"),
            ("MoM_Pct", "Next vs last actual %", "pct"), ("L3M_Avg", "L3M avg", "num"),
            ("WH_Stock", "WH stock", "num"), ("DB_Stock", "DB stock", "num"), ("Cover_Months", "Cover (months)", "pct"),
            ("FY_Budget", "Annual budget", "num"), ("FYTD_Actual", "FY to date actual", "num"),
            ("FY_Progress_Pct", "Annual progress %", "pct"),
            ("Reliability", "Reliability", "str"), ("ABC_Class", "ABC", "str")],
            "Forecast by product: system vs sales team",
            "Every product: those we forecast, active products with no sales history (no forecast possible) "
            "and products only the sales team forecasts (see Status). Last month = latest closed month: actual sales, the forecast our system made for it one month earlier, "
            "and the sales team's latest saved forecast. vs actual % = (forecast - actual) / actual. "
            "Next month: our forecast with its 80% range, next to the sales team's. "
            "Stock = month-end warehouse and distributor stock; Cover = stock / L3M average. "
            "Budget from factprimarybudget; LKR = units x distributor price (dimdistributorprice); "
            "financial year April to March."), 0, 11, 6, 14),
    ])
    product = page("product", "Product forecast", [
        place(select_filter("AgencyName", "Agency", ["forecast", "avf"]), 0, 0, 2, 2),
        place(select_filter("ItemName", "Product", ["forecast", "avf"]), 2, 0, 2, 2),
        place(select_filter("Reliability", "Reliability", ["forecast"]), 4, 0, 2, 2),
        place(line("avf", "Month", "Units", "SUM(`Qty`)", "Series", "Actual and forecast",
                   "Pick a product or agency above to focus the chart."), 0, 2, 6, 7),
        place(table("forecast", [
            ("ItemCode", "Item", "int"), ("ItemName", "Product", "str"), ("AgencyName", "Agency", "str"),
            ("Horizon", "Horizon", "str"), ("Forecast_Month", "Month", "date"),
            ("Forecast_Qty", "Forecast", "num"), ("Lower_80", "Low (80%)", "num"),
            ("Upper_80", "High (80%)", "num"), ("Demand_Qty", "Demand", "num"),
            ("Reliability", "Reliability", "str"), ("ABC_Class", "ABC", "str"),
            ("Product_Segment", "Segment", "str"), ("Reliability_Reasons", "Why", "str")],
            "Forecast by product and month",
            "Low / High: actual sales should fall in this range 8 times out of 10. "
            "Demand: what would sell with no stock-outs."), 0, 9, 6, 10),
    ])
    shortages = page("shortages", "Shortages", [
        place(select_filter("AgencyName", "Agency", ["short", "short_risk"]), 0, 0, 2, 2),
        place(select_filter("Priority_Name", "Priority", ["short", "short_risk"]), 2, 0, 2, 2),
        place(counter("short_risk", "short_products", "COUNT(DISTINCT `ItemCode`)", "Products at risk",
                      "Priority 1 to 4 (5 = review dormant, 6 = OK)."), 4, 0, 2, 2),
        place(bar("short", "AgencyName", "Lost units (6 months)", "SUM(`Lost_6m`)",
                  "Sales at risk by agency (next 6 months)"), 0, 2, 6, 6),
        place(table("short", [
            ("Priority_Name", "Priority", "str"), ("ItemCode", "Item", "int"), ("ItemName", "Product", "str"),
            ("AgencyName", "Agency", "str"), ("Action", "Action", "str"),
            ("First_Shortage_Month", "Short from", "str"), ("Start_Stock", "Stock now", "num"),
            ("Incoming_Confirmed", "Incoming", "num"), ("Next_Delivery", "Next delivery", "str"),
            ("Lead_Time_Months", "Lead time (months)", "int"), ("Lost_3m", "Lost 3 months", "num"),
            ("Lost_6m", "Lost 6 months", "num"), ("ABC", "ABC", "str"), ("Reliability", "Reliability", "str")],
            "Shortage list", "Priority 1 = act now. Lost = forecast sales that stock will not cover."), 0, 8, 6, 11),
    ])
    accuracy = page("accuracy", "Accuracy", [
        place(text("## How accurate is the forecast?\n"
                   "Every month the forecast made earlier is checked against what was actually sold. "
                   "**Accuracy % = 100 - average error**, weighted by sales: 72 % accurate means the "
                   "forecast was 28 % off on average. Higher is better. The system should beat the "
                   "simple 3-month average, the quick method a planner could use without a model."),
              0, 0, 6, 2),
        place(counter("acc_latest", "sys_acc", "MAX(`Sys_Accuracy`)", "System forecast accuracy %",
                      "Latest closed month, forecast made one month before. All forecast products."), 0, 2, 2, 3),
        place(counter("acc_latest", "ma3_acc", "MAX(`MA3_Accuracy`)", "Simple 3-month average accuracy %",
                      "Same month, using the average of the 3 months before as the forecast."), 2, 2, 2, 3),
        place(counter("acc_latest", "gain", "MAX(`Gain`)", "System better by (points)",
                      "System accuracy minus 3-month average accuracy. Above 0 = the model adds value."),
              4, 2, 2, 3),
        place(counter("fct_score", "sys_acc_team", "MAX(`Sys_Accuracy`)", "System accuracy % (vs sales team)",
                      "Only products that also have a sales team forecast."), 0, 5, 2, 3),
        place(counter("fct_score", "team_acc", "MAX(`Team_Accuracy`)", "Sales team accuracy %",
                      "Same products, the sales team's latest saved forecast."), 2, 5, 2, 3),
        place(counter("acc_latest", "bias", "MAX(`Bias`)", "Forecast vs actual sales %",
                      "Below 0 = forecast was lower than actual sales, above 0 = higher."), 4, 5, 2, 3),
        place(bar("acc_overall", "Month_Label", "Accuracy %", "AVG(`Accuracy`)",
                  "Accuracy by month: system vs simple average",
                  "Forecast made one month before. One pair of bars per closed month.",
                  sort_desc=False, color="Compared"), 0, 8, 3, 7),
        place(bar("acc_groups", "Compared", "Accuracy %", "AVG(`Accuracy`)",
                  "Accuracy by product group (latest month)",
                  "Reliability is the label each forecast row carries: trust High rows most."), 3, 8, 3, 7),
        place(select_filter("Months_Ahead", "How far ahead", ["acc"]), 0, 15, 2, 2),
        place(text("**All checks.** \"1 month ahead\" = the forecast made the month before; "
                   "\"3 months ahead\" = made 3 months before (harder). More months appear after each "
                   "monthly run."), 2, 15, 4, 2),
        place(table("acc", [
            ("Month_Label", "Month checked", "str"), ("Made_In", "Forecast made in", "str"),
            ("Months_Ahead", "How far ahead", "str"), ("Compared", "Forecast / product group", "str"),
            ("Accuracy", "Accuracy %", "pct"), ("Direction", "Direction", "str"), ("Bias", "Forecast vs actual %", "pct"),
            ("SKUs", "Products", "int"), ("Actual", "Actual units", "num"), ("Forecast", "Forecast units", "num")],
            "All checks"), 0, 17, 6, 9),
    ])
    return {"datasets": [{"name": k, "displayName": d, "queryLines": [l + "\n" for l in q.split("\n")]}
                         for k, (d, q) in DATASETS.items()],
            "pages": [overview, fc_table, product, shortages, accuracy]}


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")
