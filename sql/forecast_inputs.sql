-- =====================================================================================
-- Forecast_Net inputs that are not yet a Databricks table or view.
-- Run once in the SQL editor (re-running is safe). Then run the checks at the end.
--
-- factprimarygrn is in pharma_gold.fact, dimitem and vwitem in pharma_gold.default. If they move, change the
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
FROM pharma_gold.fact.factprimarygrn g
JOIN pharma_gold.default.dimitem i ON i.Id = g.ItemId;

-- 3. Planned lead time per product (was LeadTime.csv: code, PlanningPeriodInMonths).
--    vwitem carries the same planning period the old file had.
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_lead_time AS
SELECT
  CAST(Code AS INT)                         AS code,
  CAST(PlanningPeriodInMonths AS INT)       AS PlanningPeriodInMonths
FROM pharma_gold.default.vwitem
WHERE PlanningPeriodInMonths IS NOT NULL;

-- 4. Contract & costing purchase orders (was ConractandCostingPurchaseOrder.csv; the source keeps
--    the "Conract" spelling). pharma_gold.default.vwconractandcostingpurchaseorder holds POs from
--    2024-12-02 only. The full history (from 2019) is sqlserver_dw.dbo.vwconractandcostingpurchaseorder,
--    reachable only while the SQL Server connection works; to use it, change only the FROM line.
--    Every good read by the monthly job is saved to pharma_test.frctest.forecast_contract_po_saved;
--    if this view cannot be read, the job uses that saved copy and says so in its report.
CREATE OR REPLACE VIEW pharma_test.frctest.forecast_contract_po AS
SELECT
  CAST(ItemCode AS INT)              AS ItemCode,
  CAST(PONumber AS STRING)           AS PONumber,
  CAST(POQuantity AS DOUBLE)         AS POQuantity,
  CAST(POCreateDate AS DATE)         AS POCreateDate,
  CAST(QuantityToBeDelivered AS DOUBLE) AS QuantityToBeDelivered,
  AgreementNo,
  SupplierCode,
  SupplierName
FROM pharma_gold.default.vwconractandcostingpurchaseorder;

-- 5. Not needed as new objects (read directly, same columns as the old files):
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
--    Searched one catalog at a time, so it stays fast. The old file most likely came from the
--    SQL Server DW, so start with c1.
-- c1 / c2 search the SQL Server DW and fail while its connection is down. The answer is known
-- (vwconractandcostingpurchaseorder), so they are kept only for reference:
-- c1. SQL Server DW (columns)
-- SELECT table_schema, table_name, column_name
-- FROM sqlserver_dw.information_schema.columns
-- WHERE lower(column_name) IN ('pocreatedate', 'poquantity', 'quantitytobedelivered', 'agreementno')
-- ORDER BY table_schema, table_name;

-- c2. SQL Server DW (table names)
-- SELECT table_schema, table_name, table_type
-- FROM sqlserver_dw.information_schema.tables
-- WHERE lower(table_name) LIKE '%contract%' OR lower(table_name) LIKE '%costing%'
--    OR lower(table_name) LIKE '%purchaseorder%' OR lower(table_name) LIKE '%conract%'
-- ORDER BY table_schema, table_name;

-- c3. Gold catalog (columns and table names)
SELECT table_schema, table_name, column_name
FROM pharma_gold.information_schema.columns
WHERE lower(column_name) IN ('pocreatedate', 'poquantity', 'quantitytobedelivered', 'agreementno')
   OR lower(table_name) LIKE '%contract%' OR lower(table_name) LIKE '%costing%'
ORDER BY table_schema, table_name;

-- d. Lead-time view: how many products, and the spread of months. The old LeadTime.csv had
--    9,992 products: 0:298, 1:1428, 2:731, 3:5935, 4:1446, 5:74, 6:71, 7:6, 8:3.
SELECT PlanningPeriodInMonths, count(*) AS products
FROM pharma_test.frctest.forecast_lead_time
GROUP BY PlanningPeriodInMonths
ORDER BY PlanningPeriodInMonths;

-- e. Contract PO view vs the old file. The old file had 60,506 rows, 18,141 POs,
--    POCreateDate 2019-05-02 .. 2026-11-28, PO prefixes 49: 30,347 / 47: 18,618 / 46: 11,518 / 45: 23.
SELECT count(*) AS rows, count(DISTINCT PONumber) AS pos,
       MIN(POCreateDate) AS first_po, MAX(POCreateDate) AS last_po,
       SUM(CASE WHEN left(PONumber, 2) = '49' THEN 1 ELSE 0 END) AS po_49,
       SUM(CASE WHEN left(PONumber, 2) = '47' THEN 1 ELSE 0 END) AS po_47,
       SUM(CASE WHEN left(PONumber, 2) = '46' THEN 1 ELSE 0 END) AS po_46,
       SUM(CASE WHEN ItemCode IS NULL THEN 1 ELSE 0 END) AS missing_itemcode
FROM pharma_test.frctest.forecast_contract_po;
