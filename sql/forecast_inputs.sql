-- =====================================================================================
-- Forecast_Net inputs that are not yet a Databricks table or view.
-- Run once in the SQL editor (re-running is safe). Then run the checks at the end.
--
-- If factprimarygrn / dimitem live in another schema than pharma_gold.default, change the
-- two FROM lines in forecast_primary_grn (Catalog Explorer shows where they are).
-- =====================================================================================

-- Product list: no table needed. The forecast uses the active products (Statusnumber 1) in
-- sales_forecast_input_v2. If you created forecast_focus_items from an earlier version of this
-- file, it is no longer used and can be dropped:
DROP TABLE IF EXISTS pharma_test.frctest.forecast_focus_items;

-- 1. Product names and agencies (was Agency map.xlsx).
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_item_master AS
SELECT
  CAST(Code AS INT)  AS ItemCode,
  Name               AS ItemName,
  AgencyCode,
  AgencyName,
  Category,
  trim(Status)       AS Status
FROM pharma_gold.default.vwitem;

-- 2. Goods received (was PrimaryGRN.csv). Same columns as the old file; ItemCode from dimitem.
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_primary_grn AS
SELECT
  g.DocNumber,
  CAST(g.DocDate AS DATE)          AS DocDate,
  CAST(i.Code AS INT)              AS ItemCode,
  i.Name                           AS ItemName,
  g.Qty,
  g.Amount,
  g.PurchaseOrderNumber,
  g.BatchNumber,
  g.SLEDBBD,
  g.DateManufacture,
  g.StorageLocation
FROM pharma_gold.default.factprimarygrn g
JOIN pharma_gold.default.dimitem i ON i.Id = g.ItemId;

-- 3. Not needed as new objects (read directly, same columns as the old files):
--      ToBeGRNs.csv            -> pharma_gold.default.vwtobegrns
--      OpenPurchaseOrders.csv  -> pharma_gold.default.vwopenpurchaseorders
--      sales.csv + month_end_stock.csv -> pharma_test.frctest.sales_forecast_input_latest

-- ------------------------------------------------------------------------- checks
-- a. Active products the forecast will use (expect about 800).
SELECT count(DISTINCT itemcode) AS active_products
FROM pharma_test.frctest.sales_forecast_input_v2
WHERE Statusnumber = 1;

-- b. GRN view: expect about 120,000 rows, ItemCode never NULL, dates up to this month.
SELECT count(*) AS grn_rows,
       SUM(CASE WHEN ItemCode IS NULL THEN 1 ELSE 0 END) AS missing_itemcode,
       MIN(DocDate) AS first_grn, MAX(DocDate) AS last_grn
FROM pharma_test.frctest.forecast_primary_grn;

-- c. Where do the contract & costing POs live? (was ConractandCostingPurchaseOrder.csv:
--    PONumber 46xxxxxxxx / 49xxxxxxxx, POQuantity, POCreateDate, QuantityToBeDelivered).
--    Lists every table or view with a POCreateDate or POQuantity column.
SELECT table_catalog, table_schema, table_name, column_name
FROM system.information_schema.columns
WHERE lower(column_name) IN ('pocreatedate', 'poquantity', 'quantitytobedelivered')
ORDER BY table_catalog, table_schema, table_name;

-- d. Is there a lead-time / planning-period table? (was LeadTime.csv: code, PlanningPeriodInMonths)
SELECT table_catalog, table_schema, table_name, column_name
FROM system.information_schema.columns
WHERE lower(column_name) LIKE '%planningperiod%' OR lower(column_name) LIKE '%leadtime%'
ORDER BY table_catalog, table_schema, table_name;
