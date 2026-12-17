-- =====================================================================================
-- sales_forecast_input  v2   (input feed for Forecast_Net and the stock-out system)
-- Grain: one row per closed month x product.
--
-- The first 12 columns are the same, in the same order, as v1, so existing readers
-- keep working. New columns are added after them.
--
-- Changes from v1:
--   1. Fixed start month (2021-03-01), so history grows instead of rolling.
--   2. NULL-safe channel filter. Rows with no channel are kept and reported in
--      Null_Channel_Qty, instead of being dropped by "<> 33".
--   3. Status is trimmed ('Active ' with a space was mapped to 4 = discontinued).
--   4. Expiry is judged on the stock date (first day of next month), not month start.
--   5. Batches with no expiry date count as available and are reported in
--      WH_No_Expiry_Qty. v1 treated them as expired.
--   6. Warehouse stock is split: unrestricted / QC / blocked / short-expiry / expired.
--   7. Opening stock is given as well as month-end stock (the forecast needs opening).
--   8. Load checks: Month_Complete_Flag, WH_Snapshot_Loaded, DB_Snapshot_Loaded.
--      A month whose stock snapshot is missing must not read as a stock-out.
--   9. Tender sales (channel 33) are kept as a separate column, not lost.
--  10. Products with no sales, primary sales or stock in the whole window are left out.
--  11. Customer consignment locations (codes like 0000030055) are left out.
--  12. The stray T-SQL "go" at the end (Spark read it as a table alias) is removed.
--  13. Model columns (same names and meaning as the old sales.csv, so Forecast_Net can train on
--      this view directly): Invoice_Qty, Return_Qty, opening warehouse split
--      (Opening_WH_Unrestricted_Qty / _QC_ / _Blocked_), Bonus_Flag, Supply_Constraint_Flag,
--      First_Sale_Month (first month with a secondary sale; the forecast starts each product's
--      history there, as the old extract did).
-- =====================================================================================

CREATE OR REPLACE VIEW pharma_test.frctest.sales_forecast_input_v2 AS
WITH
params AS (
  SELECT
    DATE '2021-03-01'                          AS start_month,
    add_months(trunc(current_date(), 'MM'), -1) AS end_month      -- last calendar month
),

months AS (
  SELECT explode(sequence(start_month, end_month, INTERVAL 1 MONTH)) AS salesmonth
  FROM params
),

-- Storage locations that are not sellable stock (checked against dimstoragelocation):
-- sample, FOC, damage, expired, virtual. 3120 and 3122 are kept from v1.
excluded_locations AS (
  SELECT explode(array(
    '3112','3113','3115','3118','3120','3122','3124','3127',
    '3136','3137','3139','3242','3243','3245','3248','3254'
  )) AS loc
),

-- ---------------------------------------------------------------- product master
product AS (
  SELECT
    Code                                   AS ItemCode,
    AgencyCode,
    AgencyName,
    Category,
    trim(Status)                           AS Status,
    CASE trim(Status)
      WHEN 'Active'                   THEN 1
      WHEN 'To be discontinued'       THEN 2
      WHEN 'Temporarily Discontinued' THEN 3
      ELSE 4
    END                                    AS Statusnumber,
    COALESCE(ShortExpiryMonths, 0)         AS ShortExpiryMonths
  FROM pharma_gold.default.vwitem
  WHERE Category IN ('Pharmaceuticals', 'Veterinary', 'OTC')
    AND LEFT(CAST(Code AS STRING), 1) = '6'
),

-- ---------------------------------------------------------------- secondary (RD) sales
rdsales AS (
  SELECT
    trunc(CAST(s.`Date` AS DATE), 'MM') AS month_start,
    s.ItemCode,
    CAST(SUM(CASE WHEN COALESCE(s.DistributionChannel, -1) <> 33 THEN COALESCE(s.UnitQty, 0)   ELSE 0 END) AS DECIMAL(18,2)) AS Net_Sales_Qty,
    CAST(SUM(CASE WHEN COALESCE(s.DistributionChannel, -1) <> 33 THEN COALESCE(s.FreeQty, 0)   ELSE 0 END) AS DECIMAL(18,2)) AS Free_Qty,
    CAST(SUM(CASE WHEN COALESCE(s.DistributionChannel, -1) <> 33 THEN COALESCE(s.NetAmount, 0) ELSE 0 END) AS DECIMAL(18,2)) AS Net_Value,
    -- invoice and return lines (Net = Invoice - Return). Correct only if vwsecondarysales keeps
    -- returns as separate negative lines: check 7 in sales_forecast_input_v2_checks.sql.
    CAST(SUM(CASE WHEN COALESCE(s.DistributionChannel, -1) <> 33 AND s.UnitQty > 0 THEN s.UnitQty  ELSE 0 END) AS DECIMAL(18,2)) AS Invoice_Qty,
    CAST(SUM(CASE WHEN COALESCE(s.DistributionChannel, -1) <> 33 AND s.UnitQty < 0 THEN -s.UnitQty ELSE 0 END) AS DECIMAL(18,2)) AS Return_Qty,
    CAST(SUM(CASE WHEN s.DistributionChannel = 33               THEN COALESCE(s.UnitQty, 0)   ELSE 0 END) AS DECIMAL(18,2)) AS Tender_Sales_Qty,
    CAST(SUM(CASE WHEN s.DistributionChannel IS NULL            THEN COALESCE(s.UnitQty, 0)   ELSE 0 END) AS DECIMAL(18,2)) AS Null_Channel_Qty
  FROM pharma_gold.default.vwsecondarysales s
  JOIN product p ON p.ItemCode = s.ItemCode
  CROSS JOIN params
  WHERE CAST(s.`Date` AS DATE) >= params.start_month
    AND CAST(s.`Date` AS DATE) <  add_months(params.end_month, 1)
  GROUP BY 1, 2
),

-- ---------------------------------------------------------------- primary sales
primarysales AS (
  SELECT
    trunc(CAST(pr.`Date` AS DATE), 'MM') AS month_start,
    pr.ItemCode,
    CAST(SUM(CASE WHEN COALESCE(pr.DistributionChannel, -1) <> 33 THEN COALESCE(pr.UnitQty, 0) ELSE 0 END) AS DECIMAL(18,2)) AS Primary_Sales_Qty,
    CAST(SUM(CASE WHEN pr.DistributionChannel = 33               THEN COALESCE(pr.UnitQty, 0) ELSE 0 END) AS DECIMAL(18,2)) AS Tender_Primary_Qty
  FROM pharma_gold.default.vwprimarysales pr
  JOIN product p ON p.ItemCode = pr.ItemCode
  CROSS JOIN params
  WHERE CAST(pr.`Date` AS DATE) >= params.start_month
    AND CAST(pr.`Date` AS DATE) <  add_months(params.end_month, 1)
  GROUP BY 1, 2
),

-- ---------------------------------------------------------------- warehouse month-end stock by batch
-- Starts one month early so the first month also gets an opening stock.
wh_batch AS (
  SELECT
    trunc(CAST(s.`Month` AS DATE), 'MM')              AS month_start,
    add_months(trunc(CAST(s.`Month` AS DATE), 'MM'), 1) AS stock_date,   -- month-end snapshot = next month's opening
    s.ItemCode,
    COALESCE(s.Qty, 0)                  AS unrestricted,
    COALESCE(s.StockInQtyInspection, 0) AS qc,
    COALESCE(s.BlockedStock, 0)         AS blocked,
    CAST(s.ExpiryDate AS DATE)          AS expiry,
    p.ShortExpiryMonths
  FROM pharma_gold.default.vwSAPMonthEndStock s
  JOIN product p ON p.ItemCode = s.ItemCode
  CROSS JOIN params
  WHERE trim(CAST(s.StorageLocationCode AS STRING)) NOT IN (SELECT loc FROM excluded_locations)
    AND length(trim(CAST(s.StorageLocationCode AS STRING))) = 4        -- company warehouses only
    AND CAST(s.`Month` AS DATE) >= add_months(params.start_month, -1)
    AND CAST(s.`Month` AS DATE) <= params.end_month
),

wh_class AS (
  SELECT
    *,
    CASE
      WHEN expiry IS NULL                                     THEN 'NO_EXPIRY'
      WHEN expiry <= stock_date                               THEN 'EXPIRED'
      WHEN add_months(expiry, -ShortExpiryMonths) <= stock_date THEN 'SHORT_EXPIRY'
      ELSE 'GOOD'
    END AS expiry_class
  FROM wh_batch
),

wh AS (
  SELECT
    month_start,
    ItemCode,
    SUM(CASE WHEN expiry_class IN ('GOOD','NO_EXPIRY') THEN unrestricted + qc + blocked ELSE 0 END) AS WH_Available_Qty,
    SUM(CASE WHEN expiry_class IN ('GOOD','NO_EXPIRY') THEN unrestricted ELSE 0 END)                AS WH_Unrestricted_Qty,
    SUM(CASE WHEN expiry_class IN ('GOOD','NO_EXPIRY') THEN qc ELSE 0 END)                          AS WH_QC_Qty,
    SUM(CASE WHEN expiry_class IN ('GOOD','NO_EXPIRY') THEN blocked ELSE 0 END)                     AS WH_Blocked_Qty,
    SUM(CASE WHEN expiry_class = 'SHORT_EXPIRY' THEN unrestricted + qc + blocked ELSE 0 END)        AS WH_Short_Expiry_Qty,
    SUM(CASE WHEN expiry_class = 'EXPIRED'      THEN unrestricted + qc + blocked ELSE 0 END)        AS WH_Expired_Qty,
    SUM(CASE WHEN expiry_class = 'NO_EXPIRY'    THEN unrestricted + qc + blocked ELSE 0 END)        AS WH_No_Expiry_Qty
  FROM wh_class
  GROUP BY month_start, ItemCode
),

wh_months AS (SELECT DISTINCT month_start FROM wh_batch),

-- ---------------------------------------------------------------- distributor month-end stock
rdinv AS (
  SELECT
    trunc(CAST(s.`Month` AS DATE), 'MM') AS month_start,
    s.ItemCode,
    SUM(COALESCE(s.UnitQty, 0)) AS Distributor_Inventory_Qty
  FROM pharma_gold.default.vwdistributormonthendstock s
  JOIN product p ON p.ItemCode = s.ItemCode
  CROSS JOIN params
  WHERE CAST(s.`Month` AS DATE) >= add_months(params.start_month, -1)
    AND CAST(s.`Month` AS DATE) <= params.end_month
  GROUP BY 1, 2
),

db_months AS (SELECT DISTINCT month_start FROM rdinv),

-- ---------------------------------------------------------------- data completeness per month
-- A month is complete when its sales are at least 70 % of the average of the 6 months before.
-- Forecast_Net applies the same rule; this makes it visible in the feed too.
month_totals AS (
  SELECT month_start, SUM(Net_Sales_Qty) AS total_net
  FROM rdsales
  GROUP BY month_start
),
month_check AS (
  SELECT
    month_start,
    total_net / NULLIF(AVG(total_net) OVER (ORDER BY month_start ROWS BETWEEN 6 PRECEDING AND 1 PRECEDING), 0)
      AS Sales_Completeness_Ratio
  FROM month_totals
),

-- ---------------------------------------------------------------- products with any activity
activity AS (
  SELECT ItemCode, MIN(month_start) AS First_Activity_Month, MAX(month_start) AS Last_Activity_Month
  FROM (
    SELECT ItemCode, month_start FROM rdsales      WHERE Net_Sales_Qty <> 0 OR Tender_Sales_Qty <> 0
    UNION ALL
    SELECT ItemCode, month_start FROM primarysales WHERE Primary_Sales_Qty <> 0
    UNION ALL
    SELECT ItemCode, month_start FROM wh           WHERE WH_Available_Qty <> 0
    UNION ALL
    SELECT ItemCode, month_start FROM rdinv        WHERE Distributor_Inventory_Qty <> 0
  ) a
  GROUP BY ItemCode
),

first_sale AS (
  SELECT ItemCode, MIN(month_start) AS First_Sale_Month
  FROM rdsales
  WHERE Net_Sales_Qty <> 0
  GROUP BY ItemCode
),

-- ---------------------------------------------------------------- month x product matrix
base AS (
  SELECT
    m.salesmonth,
    p.ItemCode                                   AS itemcode,
    p.Statusnumber,
    p.Status,
    p.AgencyCode,
    p.ShortExpiryMonths,
    act.First_Activity_Month,
    fs.First_Sale_Month,
    COALESCE(rd.Net_Sales_Qty, 0)                AS Net_Sales_Qty,
    COALESCE(rd.Free_Qty, 0)                     AS Free_Qty,
    COALESCE(rd.Net_Value, 0)                    AS value,
    COALESCE(rd.Invoice_Qty, 0)                  AS Invoice_Qty,
    COALESCE(rd.Return_Qty, 0)                   AS Return_Qty,
    COALESCE(pr.Primary_Sales_Qty, 0)            AS Primary_Sales_Qty,
    COALESCE(rd.Tender_Sales_Qty, 0)             AS Tender_Sales_Qty,
    COALESCE(pr.Tender_Primary_Qty, 0)           AS Tender_Primary_Qty,
    COALESCE(rd.Null_Channel_Qty, 0)             AS Null_Channel_Qty,
    -- month-end (closing) stock
    COALESCE(wc.WH_Available_Qty, 0)             AS WH_Available_Qty,
    COALESCE(wc.WH_Unrestricted_Qty, 0)          AS WH_Unrestricted_Qty,
    COALESCE(wc.WH_QC_Qty, 0)                    AS WH_QC_Qty,
    COALESCE(wc.WH_Blocked_Qty, 0)               AS WH_Blocked_Qty,
    COALESCE(wc.WH_Short_Expiry_Qty, 0)          AS WH_Short_Expiry_Qty,
    COALESCE(wc.WH_Expired_Qty, 0)               AS WH_Expired_Qty,
    COALESCE(wc.WH_No_Expiry_Qty, 0)             AS WH_No_Expiry_Qty,
    COALESCE(dc.Distributor_Inventory_Qty, 0)    AS Distributor_Inventory_Qty,
    -- opening stock = previous month's closing
    COALESCE(wo.WH_Available_Qty, 0)             AS Opening_WH_Available_Qty,
    COALESCE(wo.WH_Unrestricted_Qty, 0)          AS Opening_WH_Unrestricted_Qty,
    COALESCE(wo.WH_QC_Qty, 0)                    AS Opening_WH_QC_Qty,
    COALESCE(wo.WH_Blocked_Qty, 0)               AS Opening_WH_Blocked_Qty,
    COALESCE(dopen.Distributor_Inventory_Qty, 0)    AS Opening_Distributor_Inventory_Qty,
    -- load checks
    (whm.month_start  IS NOT NULL)               AS WH_Snapshot_Loaded,
    (dbm.month_start  IS NOT NULL)               AS DB_Snapshot_Loaded,
    (whmo.month_start IS NOT NULL)               AS Opening_WH_Snapshot_Loaded,
    (dbmo.month_start IS NOT NULL)               AS Opening_DB_Snapshot_Loaded,
    mc.Sales_Completeness_Ratio
  FROM months m
  CROSS JOIN product p
  JOIN activity act          ON act.ItemCode = p.ItemCode
  LEFT JOIN first_sale fs    ON fs.ItemCode = p.ItemCode
  LEFT JOIN rdsales rd       ON rd.ItemCode = p.ItemCode AND rd.month_start = m.salesmonth
  LEFT JOIN primarysales pr  ON pr.ItemCode = p.ItemCode AND pr.month_start = m.salesmonth
  LEFT JOIN wh wc            ON wc.ItemCode = p.ItemCode AND wc.month_start = m.salesmonth
  LEFT JOIN wh wo            ON wo.ItemCode = p.ItemCode AND wo.month_start = add_months(m.salesmonth, -1)
  LEFT JOIN rdinv dc         ON dc.ItemCode = p.ItemCode AND dc.month_start = m.salesmonth
  LEFT JOIN rdinv dopen      ON dopen.ItemCode = p.ItemCode AND dopen.month_start = add_months(m.salesmonth, -1)
  LEFT JOIN wh_months whm    ON whm.month_start  = m.salesmonth
  LEFT JOIN db_months dbm    ON dbm.month_start  = m.salesmonth
  LEFT JOIN wh_months whmo   ON whmo.month_start = add_months(m.salesmonth, -1)
  LEFT JOIN db_months dbmo   ON dbmo.month_start = add_months(m.salesmonth, -1)
  LEFT JOIN month_check mc   ON mc.month_start   = m.salesmonth
)

SELECT
  -- ---- v1 columns, same names and order -------------------------------------------
  year(salesmonth)                               AS year,
  month(salesmonth)                              AS monthno,
  date_format(salesmonth, 'yyyyMM')              AS Time_Index,
  itemcode,
  Statusnumber,                                  -- today's status, repeated every month
  Net_Sales_Qty,
  Free_Qty,
  value,
  Primary_Sales_Qty                              AS primary_sales_qty,
  WH_Available_Qty                               AS Available_Primary_Inventory_Qty,   -- month-END
  Distributor_Inventory_Qty,                                                          -- month-END
  WH_Available_Qty + Distributor_Inventory_Qty   AS totalstock,                         -- month-END
  -- ---- new columns ------------------------------------------------------------------
  Status,
  AgencyCode,
  ShortExpiryMonths,
  First_Activity_Month,
  First_Sale_Month,
  Tender_Sales_Qty,
  Tender_Primary_Qty,
  Null_Channel_Qty,
  WH_Unrestricted_Qty,
  WH_QC_Qty,
  WH_Blocked_Qty,
  WH_Short_Expiry_Qty,
  WH_Expired_Qty,
  WH_No_Expiry_Qty,
  Opening_WH_Available_Qty,
  Opening_Distributor_Inventory_Qty,
  Opening_WH_Available_Qty + Opening_Distributor_Inventory_Qty AS Opening_Total_Stock,
  WH_Snapshot_Loaded,
  DB_Snapshot_Loaded,
  Opening_WH_Snapshot_Loaded,
  Opening_DB_Snapshot_Loaded,
  -- ---- model columns (old sales.csv names and meaning; stock = OPENING) --------------
  Invoice_Qty,
  Return_Qty,
  Opening_WH_Unrestricted_Qty,
  Opening_WH_QC_Qty,
  Opening_WH_Blocked_Qty,
  CASE WHEN Free_Qty > 0 THEN 1 ELSE 0 END                     AS Bonus_Flag,
  -- no sellable opening stock; NULL when the opening snapshot is missing (not a stock-out)
  CASE WHEN NOT Opening_WH_Snapshot_Loaded THEN NULL
       WHEN Opening_WH_Unrestricted_Qty <= 0 THEN 1 ELSE 0 END AS Supply_Constraint_Flag,
  ROUND(Sales_Completeness_Ratio, 3)             AS Sales_Completeness_Ratio,
  COALESCE(Sales_Completeness_Ratio >= 0.70, TRUE) AS Month_Complete_Flag,
  current_timestamp()                            AS Extract_Timestamp
FROM base;
