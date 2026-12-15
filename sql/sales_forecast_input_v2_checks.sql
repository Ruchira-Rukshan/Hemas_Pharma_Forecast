-- =====================================================================================
-- Checks to run BEFORE switching readers from v1 to v2.
-- v1 = pharma_test.frctest.sales_forecast_input
-- v2 = pharma_test.frctest.sales_forecast_input_v2
-- =====================================================================================

-- 1. Are rows with no channel being dropped by v1?  (any rows here = v1 loses sales)
SELECT 'secondary' AS src, year(`Date`) AS y, count(*) AS rows, sum(UnitQty) AS qty
FROM pharma_gold.default.vwsecondarysales
WHERE DistributionChannel IS NULL AND `Date` >= DATE '2021-03-01'
GROUP BY 1, 2
UNION ALL
SELECT 'primary', year(`Date`), count(*), sum(UnitQty)
FROM pharma_gold.default.vwprimarysales
WHERE DistributionChannel IS NULL AND `Date` >= DATE '2021-03-01'
GROUP BY 1, 2
ORDER BY 1, 2;

-- 2. Status values that need trimming (v1 maps these to 4 = discontinued)
SELECT Status, count(*) AS products
FROM pharma_gold.default.vwitem
WHERE Status <> trim(Status)
GROUP BY Status;

-- 3. Monthly totals, v1 vs v2 (expect: equal sales unless check 1 found NULL rows;
--    stock slightly higher in v2 from no-expiry batches and the stock-date rule)
SELECT
  coalesce(a.Time_Index, b.Time_Index)                         AS Time_Index,
  a.net   AS v1_net,   b.net   AS v2_net,
  a.wh    AS v1_wh,    b.wh    AS v2_wh,
  a.db    AS v1_db,    b.db    AS v2_db,
  b.no_exp, b.short_exp, b.null_ch, b.tender, b.complete
FROM (
  SELECT Time_Index, sum(Net_Sales_Qty) net, sum(Available_Primary_Inventory_Qty) wh, sum(Distributor_Inventory_Qty) db
  FROM pharma_test.frctest.sales_forecast_input GROUP BY Time_Index
) a
FULL OUTER JOIN (
  SELECT Time_Index, sum(Net_Sales_Qty) net, sum(Available_Primary_Inventory_Qty) wh, sum(Distributor_Inventory_Qty) db,
         sum(WH_No_Expiry_Qty) no_exp, sum(WH_Short_Expiry_Qty) short_exp, sum(Null_Channel_Qty) null_ch,
         sum(Tender_Sales_Qty) tender, max(Month_Complete_Flag) complete
  FROM pharma_test.frctest.sales_forecast_input_v2 GROUP BY Time_Index
) b ON a.Time_Index = b.Time_Index
ORDER BY 1;

-- 4. Products whose v1 and v2 values differ (should be a small, explainable set)
SELECT a.Time_Index, a.itemcode,
       a.Net_Sales_Qty AS v1_net, b.Net_Sales_Qty AS v2_net,
       a.Available_Primary_Inventory_Qty AS v1_wh, b.Available_Primary_Inventory_Qty AS v2_wh,
       b.WH_No_Expiry_Qty, a.Statusnumber AS v1_status, b.Statusnumber AS v2_status
FROM pharma_test.frctest.sales_forecast_input a
JOIN pharma_test.frctest.sales_forecast_input_v2 b
  ON a.Time_Index = b.Time_Index AND a.itemcode = b.itemcode
WHERE abs(a.Net_Sales_Qty - b.Net_Sales_Qty) > 0.5
   OR abs(a.Available_Primary_Inventory_Qty - b.Available_Primary_Inventory_Qty) > 0.5
   OR a.Statusnumber <> b.Statusnumber
ORDER BY a.Time_Index DESC, abs(a.Net_Sales_Qty - b.Net_Sales_Qty) DESC
LIMIT 200;

-- 5. Months where a stock snapshot is missing (stock = 0 there is NOT a stock-out)
SELECT Time_Index,
       max(WH_Snapshot_Loaded) AS wh_loaded,
       max(DB_Snapshot_Loaded) AS db_loaded,
       max(Sales_Completeness_Ratio) AS completeness
FROM pharma_test.frctest.sales_forecast_input_v2
GROUP BY Time_Index
HAVING NOT max(WH_Snapshot_Loaded) OR NOT max(DB_Snapshot_Loaded) OR NOT max(Month_Complete_Flag)
ORDER BY 1;

-- 6. Grain check: must return no rows
SELECT Time_Index, itemcode, count(*) AS n
FROM pharma_test.frctest.sales_forecast_input_v2
GROUP BY 1, 2
HAVING count(*) > 1;
