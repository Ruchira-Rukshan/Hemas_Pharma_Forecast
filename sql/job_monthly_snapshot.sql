-- =====================================================================================
-- Monthly job: freeze sales_forecast_input for the month that just closed.
--
-- Runs as a SQL-file task in a Databricks job, on the 5th of every month at 07:00
-- (Asia/Colombo). SAP month-end stock has always landed by the 4th.
--
-- 1. GATE    - stops with an error if last month's data is not fully loaded.
--              The job's retry setting then tries again later.
-- 2. FREEZE  - copies the whole feed into a snapshot table, tagged with the month.
--              The forecast reads this frozen copy, so a run can always be
--              repeated on exactly the data it used.
-- 3. LATEST  - refreshes the "latest" table that the forecast and dashboard read.
-- 4. LOG     - writes one row per load, for auditing.
-- 5. SUPPLY  - keeps a monthly copy of the pending deliveries (vwtobegrns) and open purchase
--              orders (vwopenpurchaseorders). Those views only show TODAY, so without a copy
--              the shortage projection can never be checked afterwards. From the second copy
--              on, each month's projection can be compared with what actually arrived.
--
-- Safe to re-run: a re-run for the same month replaces that month's snapshot.
-- Needs a SQL warehouse or DBR 14.1+ (session variables).
-- =====================================================================================

DECLARE OR REPLACE VARIABLE target_ti STRING
  DEFAULT date_format(add_months(trunc(current_date(), 'MM'), -1), 'yyyyMM');

-- --------------------------------------------------------------------- 1. GATE
SELECT
  CASE
    WHEN count(*) = 0
      THEN raise_error(concat('sales_forecast_input_v2 has no rows for ', target_ti))
    WHEN NOT max(WH_Snapshot_Loaded)
      THEN raise_error(concat('Warehouse month-end stock (vwSAPMonthEndStock) not loaded yet for ', target_ti))
    WHEN NOT max(DB_Snapshot_Loaded)
      THEN raise_error(concat('Distributor month-end stock (vwdistributormonthendstock) not loaded yet for ', target_ti))
    WHEN NOT max(Month_Complete_Flag)
      THEN raise_error(concat('Secondary sales look incomplete for ', target_ti,
                              ': ', CAST(max(Sales_Completeness_Ratio) AS STRING),
                              ' of the 6-month average (need 0.70)'))
    ELSE 'OK'
  END AS gate_result
FROM pharma_test.frctest.sales_forecast_input_v2
WHERE Time_Index = target_ti;

-- Warehouse snapshot must be roughly as big as the month before (catches half-loaded stock)
SELECT
  CASE
    WHEN cur.items < 0.8 * prev.items
      THEN raise_error(concat('Warehouse stock for ', target_ti, ' covers only ',
                              CAST(cur.items AS STRING), ' products vs ', CAST(prev.items AS STRING),
                              ' the month before - looks partly loaded'))
    ELSE 'OK'
  END AS size_check
FROM
  (SELECT count_if(Available_Primary_Inventory_Qty > 0) AS items
     FROM pharma_test.frctest.sales_forecast_input_v2 WHERE Time_Index = target_ti) cur,
  (SELECT count_if(Available_Primary_Inventory_Qty > 0) AS items
     FROM pharma_test.frctest.sales_forecast_input_v2
    WHERE Time_Index = date_format(add_months(to_date(target_ti, 'yyyyMM'), -1), 'yyyyMM')) prev;

-- --------------------------------------------------------------------- 2. FREEZE
CREATE TABLE IF NOT EXISTS pharma_test.frctest.sales_forecast_input_snapshots
COMMENT 'Monthly frozen copies of sales_forecast_input_v2. Snapshot_Month = last closed month at load time.'
AS
SELECT CAST(NULL AS STRING) AS Snapshot_Month, *
FROM pharma_test.frctest.sales_forecast_input_v2
WHERE 1 = 0;

DELETE FROM pharma_test.frctest.sales_forecast_input_snapshots
WHERE Snapshot_Month = target_ti;

INSERT INTO pharma_test.frctest.sales_forecast_input_snapshots
SELECT target_ti AS Snapshot_Month, *
FROM pharma_test.frctest.sales_forecast_input_v2
WHERE Time_Index <= target_ti;

-- --------------------------------------------------------------------- 3. LATEST
CREATE OR REPLACE TABLE pharma_test.frctest.sales_forecast_input_latest
COMMENT 'Latest frozen month of sales_forecast_input. Read this from the forecast, not the live view.'
AS
SELECT *
FROM pharma_test.frctest.sales_forecast_input_snapshots
WHERE Snapshot_Month = target_ti;

-- --------------------------------------------------------------------- 4. LOG
CREATE TABLE IF NOT EXISTS pharma_test.frctest.sales_forecast_input_load_log (
  Snapshot_Month        STRING,
  Loaded_At             TIMESTAMP,
  Rows                  BIGINT,
  Products              BIGINT,
  First_Month           STRING,
  Last_Month            STRING,
  Net_Sales_Last_Month  DECIMAL(18,2),
  WH_Stock_Last_Month   DECIMAL(18,2),
  DB_Stock_Last_Month   DECIMAL(18,2),
  Completeness_Ratio    DOUBLE
);

INSERT INTO pharma_test.frctest.sales_forecast_input_load_log
SELECT
  target_ti,
  current_timestamp(),
  count(*),
  count(DISTINCT itemcode),
  min(Time_Index),
  max(Time_Index),
  sum(CASE WHEN Time_Index = target_ti THEN Net_Sales_Qty END),
  sum(CASE WHEN Time_Index = target_ti THEN Available_Primary_Inventory_Qty END),
  sum(CASE WHEN Time_Index = target_ti THEN Distributor_Inventory_Qty END),
  max(CASE WHEN Time_Index = target_ti THEN Sales_Completeness_Ratio END)
FROM pharma_test.frctest.sales_forecast_input_snapshots
WHERE Snapshot_Month = target_ti;

-- --------------------------------------------------------------------- 5. SUPPLY
-- Same day as the forecast reads them, so each copy is exactly what that month's shortage list used.
CREATE TABLE IF NOT EXISTS pharma_test.frctest.forecast_tobegrn_snapshots
COMMENT 'Monthly copies of pharma_gold.default.vwtobegrns (pending deliveries). Snapshot_Month = last closed month at load time.'
AS
SELECT CAST(NULL AS STRING) AS Snapshot_Month, CAST(NULL AS DATE) AS Snapshot_Date, *
FROM pharma_gold.default.vwtobegrns
WHERE 1 = 0;

DELETE FROM pharma_test.frctest.forecast_tobegrn_snapshots
WHERE Snapshot_Month = target_ti;

INSERT INTO pharma_test.frctest.forecast_tobegrn_snapshots
SELECT target_ti, current_date(), *
FROM pharma_gold.default.vwtobegrns;

CREATE TABLE IF NOT EXISTS pharma_test.frctest.forecast_open_po_snapshots
COMMENT 'Monthly copies of pharma_gold.default.vwopenpurchaseorders. Snapshot_Month = last closed month at load time.'
AS
SELECT CAST(NULL AS STRING) AS Snapshot_Month, CAST(NULL AS DATE) AS Snapshot_Date, *
FROM pharma_gold.default.vwopenpurchaseorders
WHERE 1 = 0;

DELETE FROM pharma_test.frctest.forecast_open_po_snapshots
WHERE Snapshot_Month = target_ti;

INSERT INTO pharma_test.frctest.forecast_open_po_snapshots
SELECT target_ti, current_date(), *
FROM pharma_gold.default.vwopenpurchaseorders;

-- What was saved this month (shows in the task output)
SELECT 'pending deliveries' AS copy, count(*) AS rows, count(DISTINCT ItemCode) AS products
FROM pharma_test.frctest.forecast_tobegrn_snapshots WHERE Snapshot_Month = target_ti
UNION ALL
SELECT 'open purchase orders', count(*), NULL
FROM pharma_test.frctest.forecast_open_po_snapshots WHERE Snapshot_Month = target_ti;
