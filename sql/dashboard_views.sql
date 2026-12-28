-- =====================================================================================
-- Views for the Forecast_Net AI/BI dashboard (databricks/dashboards/forecast_net.lvdash.json).
-- Run once in the SQL editor AFTER the first monthly run has created the result tables
-- (forecast_net_forecast_latest, forecast_net_shortages_latest, forecast_net_scores).
-- Re-running is safe. The views always show the latest run, so nothing needs refreshing.
-- =====================================================================================

-- 1. Forecast of the latest run: every product x M+1..M+6, with names and agency.
CREATE OR REPLACE VIEW pharma_test.frctest.dash_forecast AS
SELECT
  f.ItemCode,
  coalesce(i.ItemName, CAST(f.ItemCode AS STRING))           AS ItemName,
  coalesce(i.AgencyName, 'Unknown')                          AS AgencyName,
  i.Category,
  f.Horizon,
  to_date(concat(f.Forecast_Month, '-01'))                   AS Forecast_Month,
  f.Origin_YM,
  round(f.Forecast_Qty, 0)                                   AS Forecast_Qty,
  round(f.Lower_80, 0)                                       AS Lower_80,
  round(f.Upper_80, 0)                                       AS Upper_80,
  round(f.Demand_Qty, 0)                                     AS Demand_Qty,
  f.Reliability,
  f.Reliability_Reasons,
  f.ABC_Class,
  f.Product_Segment,
  f.Demand_Pattern,
  f.Used_Model,
  f.Run_Id,
  f.Created_At_UTC
FROM pharma_test.frctest.forecast_net_forecast_latest f
LEFT JOIN pharma_test.frctest.forecast_item_master i ON i.ItemCode = f.ItemCode;

-- 2. Actual sales (last 24 closed months) next to the forecast, one row per product x month.
--    Series = 'Actual' or 'Forecast'; Lower_80 / Upper_80 only on forecast rows.
CREATE OR REPLACE VIEW pharma_test.frctest.dash_actual_vs_forecast AS
WITH hist AS (
  SELECT
    CAST(s.itemcode AS INT)                                  AS ItemCode,
    make_date(CAST(s.year AS INT), CAST(s.monthno AS INT), 1) AS Month,
    greatest(CAST(s.Net_Sales_Qty AS DOUBLE), 0)             AS Qty
  FROM pharma_test.frctest.sales_forecast_input_latest s
  WHERE make_date(CAST(s.year AS INT), CAST(s.monthno AS INT), 1)
        >= add_months((SELECT min(Forecast_Month) FROM pharma_test.frctest.dash_forecast), -24)
    AND make_date(CAST(s.year AS INT), CAST(s.monthno AS INT), 1)
        <  (SELECT min(Forecast_Month) FROM pharma_test.frctest.dash_forecast)
    AND CAST(s.itemcode AS INT) IN (SELECT DISTINCT ItemCode FROM pharma_test.frctest.dash_forecast)
)
SELECT h.ItemCode, d.ItemName, d.AgencyName, h.Month, 'Actual' AS Series,
       h.Qty, CAST(NULL AS DOUBLE) AS Lower_80, CAST(NULL AS DOUBLE) AS Upper_80
FROM hist h
JOIN (SELECT DISTINCT ItemCode, ItemName, AgencyName FROM pharma_test.frctest.dash_forecast) d
  ON d.ItemCode = h.ItemCode
UNION ALL
SELECT ItemCode, ItemName, AgencyName, Forecast_Month AS Month, 'Forecast' AS Series,
       Forecast_Qty AS Qty, Lower_80, Upper_80
FROM pharma_test.frctest.dash_forecast;

-- 3. Shortage list of the latest run (fixed columns only; the month-by-month columns change each run).
CREATE OR REPLACE VIEW pharma_test.frctest.dash_shortages AS
SELECT
  s.Priority,
  CASE s.Priority WHEN 1 THEN '1 Urgent / expedite' WHEN 2 THEN '2 Order this month'
                  WHEN 3 THEN '3 Plan ahead'        WHEN 4 THEN '4 Watch'
                  WHEN 5 THEN '5 Review (dormant / phase-out)' ELSE '6 OK' END AS Priority_Name,
  s.ItemCode,
  coalesce(i.ItemName, s.Product)                            AS ItemName,
  coalesce(i.AgencyName, 'Unknown')                          AS AgencyName,
  s.Action,
  s.First_Shortage_Month,
  s.First_Risk_Month,
  round(s.Start_Stock, 0)                                    AS Start_Stock,
  round(s.Start_WH, 0)                                       AS Start_WH,
  round(s.Start_Distributor, 0)                              AS Start_Distributor,
  round(s.Incoming_Confirmed, 0)                             AS Incoming_Confirmed,
  s.Next_Delivery,
  round(s.Contract_Open_Qty, 0)                              AS Contract_Open_Qty,
  s.Lead_Time_Months,
  s.Lead_Time_Source,
  round(s.Lost_3m, 0)                                        AS Lost_3m,
  round(s.Lost_6m, 0)                                        AS Lost_6m,
  round(s.Lost_Unavoidable, 0)                               AS Lost_Unavoidable,
  s.ABC,
  s.Reliability,
  s.Segment,
  s.Origin_YM,
  s.Run_Id
FROM pharma_test.frctest.forecast_net_shortages_latest s
LEFT JOIN pharma_test.frctest.forecast_item_master i ON i.ItemCode = s.ItemCode;

-- 4. Accuracy of every scored forecast (lower WAPE = better). MA3 is the simple 3-month average,
--    kept as the yardstick the model has to beat.
CREATE OR REPLACE VIEW pharma_test.frctest.dash_accuracy AS
SELECT
  Run_Id,
  Origin_YM,
  Horizon,
  to_date(concat(Forecast_Month, '-01'))                     AS Forecast_Month,
  CASE Method WHEN 'Forecast' THEN 'Forecast (model)'
              WHEN 'MA3'      THEN '3-month average'
              ELSE Method END                                AS Method,
  SKUs,
  round(Actual, 0)                                           AS Actual,
  round(Forecast, 0)                                         AS Forecast,
  round(WAPE, 1)                                             AS WAPE,
  round(Bias, 1)                                             AS Bias,
  Actuals_Source
FROM pharma_test.frctest.forecast_net_scores
WHERE Method IN ('Forecast', 'MA3', 'Forecast (High reliability)', 'Forecast (Medium reliability)',
                 'Forecast (Low reliability)', 'Forecast (New products)', 'Forecast (Established products)');

-- 5. Sales team forecast (factuploadforecast): the newest saved version for each product and month.
--    Planners save a new version every month for the months ahead; the latest one is the one in use.
--    If the table is not found, run:  SHOW TABLES IN pharma_gold.fact LIKE '*forecast*'
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_sales_team AS
SELECT ItemCode, Target_YM, Qty AS Team_Forecast_Qty, Saved_YM, Uploaded_At
FROM (
  SELECT
    CAST(i.Code AS INT)                                      AS ItemCode,
    CAST(floor(u.MonthId / 100) AS INT)                      AS Target_YM,
    CAST(floor(u.SavedMonthId / 100) AS INT)                 AS Saved_YM,
    CAST(u.Qty AS DOUBLE)                                    AS Qty,
    u.CreationDate                                           AS Uploaded_At,
    row_number() OVER (PARTITION BY i.Code, u.MonthId
                       ORDER BY u.SavedMonthId DESC, u.CreationDate DESC) AS rn
  FROM pharma_gold.fact.factuploadforecast u
  JOIN pharma_gold.default.dimitem i ON i.Id = u.ItemId
) t
WHERE rn = 1;

-- 6. Forecast table, one row per product (like the Forecast tab of the old local dashboard):
--    last closed month: actual vs our forecast vs the sales team's forecast, and each one's error;
--    next month: our forecast (with its 80% range) vs the sales team's; plus L3M average, stock and cover.
--    "Our forecast for last month" = M+1 of the latest run made one month earlier.
CREATE OR REPLACE VIEW pharma_test.frctest.dash_forecast_table AS
WITH lat AS (
  SELECT * FROM pharma_test.frctest.forecast_net_forecast_latest
),
m AS (
  SELECT
    max(Origin_YM)                                                                        AS last_ym,
    CAST(date_format(add_months(to_date(CAST(max(Origin_YM) AS STRING), 'yyyyMM'),  1), 'yyyyMM') AS INT) AS next_ym,
    CAST(date_format(add_months(to_date(CAST(max(Origin_YM) AS STRING), 'yyyyMM'), -1), 'yyyyMM') AS INT) AS prev_ym,
    CAST(date_format(add_months(to_date(CAST(max(Origin_YM) AS STRING), 'yyyyMM'), -3), 'yyyyMM') AS INT) AS l3m_from
  FROM lat
),
prev_run AS (
  SELECT max(f.Run_Id) AS Run_Id
  FROM pharma_test.frctest.forecast_net_forecast f CROSS JOIN m
  WHERE f.Origin_YM = m.prev_ym
),
prev AS (
  SELECT f.ItemCode, f.Forecast_Qty
  FROM pharma_test.frctest.forecast_net_forecast f
  JOIN prev_run r ON f.Run_Id = r.Run_Id
  WHERE f.Horizon = 'M+1'
),
nxt AS (
  SELECT ItemCode, Forecast_Qty, Lower_80, Upper_80, Reliability, ABC_Class, Product_Segment
  FROM lat WHERE Horizon = 'M+1'
),
act AS (
  SELECT
    CAST(s.itemcode AS INT)                                                                AS ItemCode,
    sum(CASE WHEN CAST(s.Time_Index AS INT) = m.last_ym THEN greatest(CAST(s.Net_Sales_Qty AS DOUBLE), 0) END) AS Last_Actual,
    sum(CASE WHEN CAST(s.Time_Index AS INT) = m.prev_ym THEN greatest(CAST(s.Net_Sales_Qty AS DOUBLE), 0) END) AS Prior_Actual,
    sum(CASE WHEN CAST(s.Time_Index AS INT) > m.l3m_from AND CAST(s.Time_Index AS INT) <= m.last_ym
             THEN greatest(CAST(s.Net_Sales_Qty AS DOUBLE), 0) ELSE 0 END) / 3                AS L3M_Avg,
    sum(CASE WHEN CAST(s.Time_Index AS INT) = m.last_ym
             THEN greatest(CAST(s.Available_Primary_Inventory_Qty AS DOUBLE), 0) END)         AS WH_Stock,
    sum(CASE WHEN CAST(s.Time_Index AS INT) = m.last_ym
             THEN greatest(CAST(s.Distributor_Inventory_Qty AS DOUBLE), 0) END)               AS DB_Stock
  FROM pharma_test.frctest.sales_forecast_input_latest s CROSS JOIN m
  GROUP BY CAST(s.itemcode AS INT)
),
team_last AS (
  SELECT t.ItemCode, t.Team_Forecast_Qty FROM pharma_test.frctest.forecast_sales_team t JOIN m ON t.Target_YM = m.last_ym
),
team_next AS (
  SELECT t.ItemCode, t.Team_Forecast_Qty FROM pharma_test.frctest.forecast_sales_team t JOIN m ON t.Target_YM = m.next_ym
)
SELECT
  coalesce(i.AgencyName, 'Unknown')                                       AS AgencyName,
  n.ItemCode,
  coalesce(i.ItemName, CAST(n.ItemCode AS STRING))                         AS ItemName,
  i.Category,
  to_date(CAST(m.last_ym AS STRING), 'yyyyMM')                             AS Last_Month,
  round(a.Last_Actual, 0)                                                  AS Last_Actual,
  round(p.Forecast_Qty, 0)                                                 AS Last_Sys_Forecast,
  round(tl.Team_Forecast_Qty, 0)                                           AS Last_Team_Forecast,
  round(100 * (p.Forecast_Qty - a.Last_Actual) / nullif(a.Last_Actual, 0), 1)          AS Sys_vs_Actual_Pct,
  round(100 * (tl.Team_Forecast_Qty - a.Last_Actual) / nullif(a.Last_Actual, 0), 1)    AS Team_vs_Actual_Pct,
  CASE WHEN p.Forecast_Qty IS NULL OR tl.Team_Forecast_Qty IS NULL OR a.Last_Actual IS NULL THEN NULL
       WHEN abs(p.Forecast_Qty - a.Last_Actual) < abs(tl.Team_Forecast_Qty - a.Last_Actual) THEN 'System'
       WHEN abs(p.Forecast_Qty - a.Last_Actual) > abs(tl.Team_Forecast_Qty - a.Last_Actual) THEN 'Sales team'
       ELSE 'Same' END                                                     AS Closer_To_Actual,
  to_date(CAST(m.next_ym AS STRING), 'yyyyMM')                             AS Next_Month,
  round(n.Forecast_Qty, 0)                                                 AS Next_Sys_Forecast,
  round(n.Lower_80, 0)                                                     AS Next_Low_80,
  round(n.Upper_80, 0)                                                     AS Next_High_80,
  round(tn.Team_Forecast_Qty, 0)                                           AS Next_Team_Forecast,
  round(100 * (n.Forecast_Qty - tn.Team_Forecast_Qty) / nullif(tn.Team_Forecast_Qty, 0), 1) AS Sys_vs_Team_Pct,
  round(100 * (n.Forecast_Qty - a.Last_Actual) / nullif(a.Last_Actual, 0), 1)           AS MoM_Pct,
  round(a.L3M_Avg, 0)                                                      AS L3M_Avg,
  round(a.WH_Stock, 0)                                                     AS WH_Stock,
  round(a.DB_Stock, 0)                                                     AS DB_Stock,
  round((coalesce(a.WH_Stock, 0) + coalesce(a.DB_Stock, 0)) / nullif(a.L3M_Avg, 0), 1)  AS Cover_Months,
  n.Reliability,
  n.ABC_Class,
  n.Product_Segment
FROM nxt n
CROSS JOIN m
LEFT JOIN prev p       ON p.ItemCode = n.ItemCode
LEFT JOIN act a        ON a.ItemCode = n.ItemCode
LEFT JOIN team_last tl ON tl.ItemCode = n.ItemCode
LEFT JOIN team_next tn ON tn.ItemCode = n.ItemCode
LEFT JOIN pharma_test.frctest.forecast_item_master i ON i.ItemCode = n.ItemCode;

-- ------------------------------------------------------------------------- checks
-- a. Forecast rows (expect about 800 products x 6).
SELECT count(*) AS rows, count(DISTINCT ItemCode) AS products FROM pharma_test.frctest.dash_forecast;
-- b. Actual + forecast months present.
SELECT Series, min(Month) AS first_month, max(Month) AS last_month, count(*) AS rows
FROM pharma_test.frctest.dash_actual_vs_forecast GROUP BY Series;
-- c. Shortages by priority.
SELECT Priority, count(*) AS products FROM pharma_test.frctest.dash_shortages GROUP BY Priority ORDER BY Priority;
-- d. Forecast table: products, and how many have each comparison figure.
SELECT count(*) AS products, count(Last_Sys_Forecast) AS with_last_sys, count(Last_Team_Forecast) AS with_last_team,
       count(Next_Team_Forecast) AS with_next_team, min(Last_Month) AS last_month, min(Next_Month) AS next_month
FROM pharma_test.frctest.dash_forecast_table;
