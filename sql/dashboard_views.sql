-- =====================================================================================
-- Views for the Forecast_Net AI/BI dashboard (databricks/dashboards/forecast_net.lvdash.json).
-- Run once in the SQL editor AFTER the first monthly run has created the result tables
-- (forecast_net_forecast_latest, forecast_net_shortages_latest, forecast_net_scores).
-- Re-running is safe. The views always show the latest run, so nothing needs refreshing.
-- =====================================================================================

-- 0a. Budget by product and month (factprimarybudget): units and value. Rows for the same product and
--     month are added up. The month is the first 6 digits of DateId, so yyyyMMdd, yyyyMM and dates all work.
--     ItemId in this table may be the item code itself or the dimitem Id (many Ids are also valid codes, so the
--     numbers alone cannot tell). The budget also stores ItemName, so the view uses whichever reading gives
--     matching product names for more items. Matched_By says which one was used; check h shows the counts.
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_budget AS
WITH items AS (
  SELECT Id, CAST(Code AS INT) AS Code, upper(trim(Name)) AS Name_U FROM pharma_gold.default.dimitem
),
score AS (
  SELECT
    count(DISTINCT CASE WHEN upper(trim(b.ItemName)) = c.Name_U THEN b.ItemId END) AS by_code_names,
    count(DISTINCT CASE WHEN upper(trim(b.ItemName)) = i.Name_U THEN b.ItemId END) AS by_id_names,
    count(DISTINCT c.Code)                                                        AS by_code_keys,
    count(DISTINCT i.Id)                                                          AS by_id_keys
  FROM pharma_gold.fact.factprimarybudget b
  LEFT JOIN items c ON c.Code = CAST(b.ItemId AS INT)
  LEFT JOIN items i ON i.Id = b.ItemId
),
k AS (
  SELECT CASE WHEN by_code_names > by_id_names
                OR (by_code_names = by_id_names AND by_code_keys >= by_id_keys) THEN 'item code' ELSE 'dimitem Id' END AS Matched_By
  FROM score
)
SELECT
  CASE WHEN k.Matched_By = 'item code' THEN CAST(b.ItemId AS INT) ELSE i.Code END         AS ItemCode,
  CAST(substr(regexp_replace(CAST(b.DateId AS STRING), '-', ''), 1, 6) AS INT)          AS Budget_YM,
  sum(CAST(b.Qty AS DOUBLE))                                                            AS Budget_Qty,
  sum(CAST(b.Value AS DOUBLE))                                                          AS Budget_Value,
  k.Matched_By
FROM pharma_gold.fact.factprimarybudget b
CROSS JOIN k
LEFT JOIN items i ON i.Id = b.ItemId
WHERE k.Matched_By = 'item code' OR i.Code IS NOT NULL
GROUP BY 1, 2, k.Matched_By;

-- 0b. Distributor unit price by product and month (dimdistributorprice). One price per product and month:
--     if the table holds several (check e below), the highest is kept so the budget rows never double.
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_distributor_price AS
SELECT
  CAST(i.Code AS INT)                                                             AS ItemCode,
  CAST(substr(regexp_replace(CAST(p.MonthId AS STRING), '-', ''), 1, 6) AS INT)   AS Price_YM,
  max(CAST(p.UnitPrice AS DOUBLE))                                                AS Unit_Price
FROM pharma_gold.dimension.dimdistributorprice p
JOIN pharma_gold.default.dimitem i ON i.Id = p.ItemId
WHERE p.UnitPrice > 0
GROUP BY CAST(i.Code AS INT), CAST(substr(regexp_replace(CAST(p.MonthId AS STRING), '-', ''), 1, 6) AS INT);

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
FROM pharma_test.frctest.dash_forecast
UNION ALL
SELECT b.ItemCode, d.ItemName, d.AgencyName, to_date(CAST(b.Budget_YM AS STRING), 'yyyyMM') AS Month,
       'Budget' AS Series, b.Budget_Qty AS Qty, CAST(NULL AS DOUBLE) AS Lower_80, CAST(NULL AS DOUBLE) AS Upper_80
FROM pharma_test.frctest.forecast_budget b
JOIN (SELECT DISTINCT ItemCode, ItemName, AgencyName FROM pharma_test.frctest.dash_forecast) d
  ON d.ItemCode = b.ItemCode
WHERE to_date(CAST(b.Budget_YM AS STRING), 'yyyyMM')
      >= add_months((SELECT min(Forecast_Month) FROM pharma_test.frctest.dash_forecast), -24)
  AND to_date(CAST(b.Budget_YM AS STRING), 'yyyyMM')
      <= (SELECT max(Forecast_Month) FROM pharma_test.frctest.dash_forecast);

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

-- 4. Accuracy of every scored forecast. Accuracy % = 100 - WAPE (WAPE = total absolute error / total
--    actual sales), so 72 % accurate = 28 % off on average. MA3 is the simple 3-month average, kept as
--    the yardstick the model has to beat. If a forecast month was scored by more than one run made from
--    the same month (a re-run), only the newest run is kept.
CREATE OR REPLACE VIEW pharma_test.frctest.dash_accuracy AS
SELECT
  Run_Id,
  Origin_YM,
  concat(substr(CAST(Origin_YM AS STRING), 1, 4), '-', substr(CAST(Origin_YM AS STRING), 5, 2)) AS Made_In,
  Horizon,
  concat(CAST(substr(Horizon, 3) AS STRING),
         CASE WHEN Horizon = 'M+1' THEN ' month ahead' ELSE ' months ahead' END) AS Months_Ahead,
  to_date(concat(Forecast_Month, '-01'))                     AS Forecast_Month,
  Forecast_Month                                             AS Month_Label,
  CASE Method WHEN 'Forecast' THEN 'Forecast (model)'
              WHEN 'MA3'      THEN '3-month average'
              ELSE Method END                                AS Method,
  CASE Method WHEN 'Forecast'                       THEN 'System forecast'
              WHEN 'MA3'                            THEN 'Simple 3-month average'
              WHEN 'Forecast (High reliability)'    THEN 'High reliability products'
              WHEN 'Forecast (Medium reliability)'  THEN 'Medium reliability products'
              WHEN 'Forecast (Low reliability)'     THEN 'Low reliability products'
              WHEN 'Forecast (New products)'        THEN 'New products'
              WHEN 'Forecast (Established products)' THEN 'Established products'
              ELSE Method END                                AS Compared,
  CASE WHEN Method IN ('Forecast', 'MA3') THEN 'Overall' ELSE 'Product group' END AS Compare_Type,
  SKUs,
  round(Actual, 0)                                           AS Actual,
  round(Forecast, 0)                                         AS Forecast,
  greatest(0, round(100 - WAPE, 1))                          AS Accuracy,
  round(WAPE, 1)                                             AS WAPE,
  round(Bias, 1)                                             AS Bias,
  CASE WHEN Bias < -2 THEN 'Forecast too low'
       WHEN Bias > 2  THEN 'Forecast too high'
       ELSE 'About right' END                                AS Direction,
  Actuals_Source
FROM (
  SELECT *, max(Run_Id) OVER (PARTITION BY Origin_YM) AS newest_run
  FROM pharma_test.frctest.forecast_net_scores
) s
WHERE Run_Id = newest_run
  AND Method IN ('Forecast', 'MA3', 'Forecast (High reliability)', 'Forecast (Medium reliability)',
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
--    Rows = every product we forecast, every active product (some have never sold, so there is
--    nothing to forecast), and every product the sales team forecasts for next month. Forecast_Note says which.
CREATE OR REPLACE VIEW pharma_test.frctest.dash_forecast_table AS
WITH lat AS (
  SELECT * FROM pharma_test.frctest.forecast_net_forecast_latest
),
m AS (
  SELECT
    max(Origin_YM)                                                                        AS last_ym,
    CAST(date_format(add_months(to_date(CAST(max(Origin_YM) AS STRING), 'yyyyMM'),  1), 'yyyyMM') AS INT) AS next_ym,
    CAST(date_format(add_months(to_date(CAST(max(Origin_YM) AS STRING), 'yyyyMM'), -1), 'yyyyMM') AS INT) AS prev_ym,
    CAST(date_format(add_months(to_date(CAST(max(Origin_YM) AS STRING), 'yyyyMM'), -3), 'yyyyMM') AS INT) AS l3m_from,
    -- financial year April..March that the last closed month belongs to
    CASE WHEN max(Origin_YM) % 100 >= 4 THEN floor(max(Origin_YM) / 100) * 100 + 4
         ELSE (floor(max(Origin_YM) / 100) - 1) * 100 + 4 END                             AS fy_from,
    CASE WHEN max(Origin_YM) % 100 >= 4 THEN (floor(max(Origin_YM) / 100) + 1) * 100 + 3
         ELSE floor(max(Origin_YM) / 100) * 100 + 3 END                                   AS fy_to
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
             THEN greatest(CAST(s.Distributor_Inventory_Qty AS DOUBLE), 0) END)               AS DB_Stock,
    sum(CASE WHEN CAST(s.Time_Index AS INT) BETWEEN m.fy_from AND m.last_ym
             THEN greatest(CAST(s.Net_Sales_Qty AS DOUBLE), 0) ELSE 0 END)                    AS FYTD_Actual,
    max(CASE WHEN CAST(s.Time_Index AS INT) = m.last_ym THEN CAST(s.Statusnumber AS INT) END) AS Status_No,
    max(CASE WHEN CAST(s.Time_Index AS INT) = m.last_ym THEN s.Status END)                  AS Status,
    sum(greatest(CAST(s.Net_Sales_Qty AS DOUBLE), 0))                                       AS Lifetime_Sales
  FROM pharma_test.frctest.sales_forecast_input_latest s CROSS JOIN m
  GROUP BY CAST(s.itemcode AS INT)
),
team_last AS (
  SELECT t.ItemCode, t.Team_Forecast_Qty FROM pharma_test.frctest.forecast_sales_team t JOIN m ON t.Target_YM = m.last_ym
),
team_next AS (
  SELECT t.ItemCode, t.Team_Forecast_Qty FROM pharma_test.frctest.forecast_sales_team t JOIN m ON t.Target_YM = m.next_ym
),
bud AS (
  SELECT
    b.ItemCode,
    sum(CASE WHEN b.Budget_YM = m.last_ym THEN b.Budget_Qty END)                          AS Last_Budget,
    sum(CASE WHEN b.Budget_YM = m.next_ym THEN b.Budget_Qty END)                          AS Next_Budget,
    sum(CASE WHEN b.Budget_YM = m.next_ym THEN b.Budget_Value END)                        AS Next_Budget_Value,
    sum(CASE WHEN b.Budget_YM BETWEEN m.fy_from AND m.fy_to THEN b.Budget_Qty END)        AS FY_Budget,
    sum(CASE WHEN b.Budget_YM BETWEEN m.fy_from AND m.last_ym THEN b.Budget_Qty END)      AS FYTD_Budget
  FROM pharma_test.frctest.forecast_budget b CROSS JOIN m
  GROUP BY b.ItemCode
),
products AS (
  SELECT ItemCode FROM nxt
  UNION
  SELECT ItemCode FROM act WHERE Status_No = 1
  UNION
  SELECT ItemCode FROM team_next
),
price AS (            -- newest price at or before next month
  SELECT ItemCode, Unit_Price
  FROM (
    SELECT p.ItemCode, p.Unit_Price,
           row_number() OVER (PARTITION BY p.ItemCode ORDER BY p.Price_YM DESC) AS rn
    FROM pharma_test.frctest.forecast_distributor_price p CROSS JOIN m
    WHERE p.Price_YM <= m.next_ym
  ) x
  WHERE rn = 1
)
SELECT
  coalesce(i.AgencyName, 'Unknown')                                       AS AgencyName,
  pd.ItemCode,
  coalesce(i.ItemName, CAST(pd.ItemCode AS STRING))                        AS ItemName,
  CASE WHEN n.ItemCode IS NOT NULL THEN 'Forecast'
       WHEN a.Status_No = 1 AND coalesce(a.Lifetime_Sales, 0) = 0 THEN 'Active, never sold: no forecast'
       WHEN a.Status_No = 1 THEN 'Active, no forecast'
       ELSE concat('Not active (', coalesce(a.Status, 'not in sales feed'), '): sales team only') END AS Forecast_Note,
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
  round(pr.Unit_Price, 2)                                                  AS Unit_Price,
  round(b.Last_Budget, 0)                                                  AS Last_Budget,
  round(100 * a.Last_Actual / nullif(b.Last_Budget, 0), 1)                 AS Achievement_Pct,
  round(b.Next_Budget, 0)                                                  AS Next_Budget,
  round(100 * (n.Forecast_Qty - b.Next_Budget) / nullif(b.Next_Budget, 0), 1)           AS Sys_vs_Budget_Pct,
  round(100 * (tn.Team_Forecast_Qty - b.Next_Budget) / nullif(b.Next_Budget, 0), 1)     AS Team_vs_Budget_Pct,
  round(n.Forecast_Qty * pr.Unit_Price, 0)                                 AS Next_Sys_Value,
  round(tn.Team_Forecast_Qty * pr.Unit_Price, 0)                           AS Next_Team_Value,
  round(b.Next_Budget_Value, 0)                                            AS Next_Budget_Value,
  round(b.FY_Budget, 0)                                                    AS FY_Budget,
  round(b.FYTD_Budget, 0)                                                  AS FYTD_Budget,
  round(a.FYTD_Actual, 0)                                                  AS FYTD_Actual,
  round(100 * a.FYTD_Actual / nullif(b.FY_Budget, 0), 1)                   AS FY_Progress_Pct,
  n.Reliability,
  n.ABC_Class,
  n.Product_Segment
FROM products pd
CROSS JOIN m
LEFT JOIN nxt n        ON n.ItemCode = pd.ItemCode
LEFT JOIN prev p       ON p.ItemCode = pd.ItemCode
LEFT JOIN act a        ON a.ItemCode = pd.ItemCode
LEFT JOIN team_last tl ON tl.ItemCode = pd.ItemCode
LEFT JOIN team_next tn ON tn.ItemCode = pd.ItemCode
LEFT JOIN bud b        ON b.ItemCode = pd.ItemCode
LEFT JOIN price pr     ON pr.ItemCode = pd.ItemCode
LEFT JOIN pharma_test.frctest.forecast_item_master i ON i.ItemCode = pd.ItemCode;

-- ------------------------------------------------------------------------- checks
-- a. Forecast rows (expect about 800 products x 6).
SELECT count(*) AS rows, count(DISTINCT ItemCode) AS products FROM pharma_test.frctest.dash_forecast;
-- b. Actual + forecast months present.
SELECT Series, min(Month) AS first_month, max(Month) AS last_month, count(*) AS rows
FROM pharma_test.frctest.dash_actual_vs_forecast GROUP BY Series;
-- c. Shortages by priority.
SELECT Priority, count(*) AS products FROM pharma_test.frctest.dash_shortages GROUP BY Priority ORDER BY Priority;
-- d0. Forecast table rows by kind (Forecast / active never sold / not active, sales team only).
SELECT Forecast_Note, count(*) AS products, round(sum(Next_Team_Forecast), 0) AS sales_team_next_month
FROM pharma_test.frctest.dash_forecast_table GROUP BY Forecast_Note ORDER BY products DESC;
-- d. Forecast table: products, and how many have each comparison figure.
SELECT count(*) AS products, count(Last_Sys_Forecast) AS with_last_sys, count(Last_Team_Forecast) AS with_last_team,
       count(Next_Team_Forecast) AS with_next_team, min(Last_Month) AS last_month, min(Next_Month) AS next_month
FROM pharma_test.frctest.dash_forecast_table;
-- e. Price grain: rows per product and month in the source (more than 1 = several price lists; the view keeps the highest).
SELECT count(*) AS item_months, sum(CASE WHEN n > 1 THEN 1 ELSE 0 END) AS item_months_with_several_prices, max(n) AS most_prices
FROM (SELECT ItemId, MonthId, count(*) AS n FROM pharma_gold.dimension.dimdistributorprice GROUP BY ItemId, MonthId) x;
-- f. Budget and price month keys as read (expect yyyyMM such as 202612) and how many products each covers.
SELECT 'budget' AS source, min(Budget_YM) AS first_month, max(Budget_YM) AS last_month, count(DISTINCT ItemCode) AS products
FROM pharma_test.frctest.forecast_budget
UNION ALL
SELECT 'price', min(Price_YM), max(Price_YM), count(DISTINCT ItemCode) FROM pharma_test.frctest.forecast_distributor_price;
-- g. Forecast table: budget and price coverage.
SELECT count(*) AS products, count(Next_Budget) AS with_next_budget, count(Unit_Price) AS with_price,
       round(100 * sum(Last_Actual) / sum(CASE WHEN Last_Budget > 0 THEN Last_Budget END), 1) AS last_month_achievement_pct
FROM pharma_test.frctest.dash_forecast_table;
-- h. Budget product key: how many budget items get the same product NAME when ItemId is read as the item
--    code vs as the dimitem Id, and which one the view uses (Matched_By).
WITH items AS (SELECT Id, CAST(Code AS INT) AS Code, upper(trim(Name)) AS Name_U FROM pharma_gold.default.dimitem)
SELECT count(DISTINCT b.ItemId)                                                          AS budget_items,
       count(DISTINCT CASE WHEN upper(trim(b.ItemName)) = c.Name_U THEN b.ItemId END)    AS name_matches_as_item_code,
       count(DISTINCT CASE WHEN upper(trim(b.ItemName)) = i.Name_U THEN b.ItemId END)    AS name_matches_as_dimitem_id,
       (SELECT max(Matched_By) FROM pharma_test.frctest.forecast_budget)                 AS view_uses
FROM pharma_gold.fact.factprimarybudget b
LEFT JOIN items c ON c.Code = CAST(b.ItemId AS INT)
LEFT JOIN items i ON i.Id = b.ItemId;
-- i. Budget by month as the source holds it (the last 15 months on file).
SELECT substr(regexp_replace(CAST(DateId AS STRING), '-', ''), 1, 6) AS month, count(DISTINCT ItemId) AS items,
       round(sum(Qty), 0) AS budget_units, round(sum(Value), 0) AS budget_value
FROM pharma_gold.fact.factprimarybudget
GROUP BY 1 ORDER BY 1 DESC LIMIT 15;
