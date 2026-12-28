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

-- ------------------------------------------------------------------------- checks
-- a. Forecast rows (expect about 800 products x 6).
SELECT count(*) AS rows, count(DISTINCT ItemCode) AS products FROM pharma_test.frctest.dash_forecast;
-- b. Actual + forecast months present.
SELECT Series, min(Month) AS first_month, max(Month) AS last_month, count(*) AS rows
FROM pharma_test.frctest.dash_actual_vs_forecast GROUP BY Series;
-- c. Shortages by priority.
SELECT Priority, count(*) AS products FROM pharma_test.frctest.dash_shortages GROUP BY Priority ORDER BY Priority;
