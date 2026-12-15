/* =====================================================================
   Monthly sales extract for forecasting  ->  data/sales.csv
   Changes vs. the previous query (marked  -- FIX):
     FIX 1  Closed months only: the month grid stops at the LAST CLOSED month,
            so the running current month can never enter the file.
     FIX 2  No integer truncation: quantities are cast to DECIMAL before dividing
            by Conversion (int / int previously dropped the fraction).
     FIX 3  No ambiguous column: Secondary_Sales_Qty (= Invoice_Qty) is removed.
            Forecast target is Net_Sales_Qty. Invoice_Qty stays for analysis.
   Everything else (filters, month-shift of stock, flags) is unchanged.
   ===================================================================== */
DECLARE @FirstMonth DATE = '2021-03-01';
DECLARE @CurrentMonthStart DATE = DATEFROMPARTS(YEAR(GETDATE()), MONTH(GETDATE()), 1);  -- FIX 1

WITH
-- 1. Month grid: March 2021 up to the last CLOSED month (excludes current month)
Months AS (
    SELECT DISTINCT [MonthNo], [Year], DATEFROMPARTS([Year], [MonthNo], 1) AS Month_Start
    FROM [DW].[dbo].[DimDate]
    WHERE [Date] >= @FirstMonth AND [Date] < @CurrentMonthStart                         -- FIX 1
),
-- 2. First sale month per item
FirstSale AS (
    SELECT ItemId, MIN(DATEFROMPARTS(YEAR([Date]), MONTH([Date]), 1)) AS First_Sale_Month
    FROM [DW].[dbo].[FactSales]
    WHERE [Date] >= @FirstMonth AND [Date] < @CurrentMonthStart                          -- FIX 1
    GROUP BY ItemId
),
-- 3. Month x Item grid from each item's first sale
BaseGrid AS (
    SELECT m.Month_Start, m.[Year], m.MonthNo, fs.ItemId
    FROM Months m
    INNER JOIN FirstSale fs ON m.Month_Start >= fs.First_Sale_Month
),
-- 4. Secondary sales (INV = invoice, RET = return; returns stored negative)
SecondarySales AS (
    SELECT DATEFROMPARTS(YEAR([Date]), MONTH([Date]), 1) AS Month_Start, s.ItemId,
           CAST(SUM(CASE WHEN [Type] = 'INV' THEN ISNULL(UnitQty, 0) ELSE 0 END) AS DECIMAL(18,4))
               / NULLIF(CAST(MAX(I.Conversion) AS DECIMAL(18,4)), 0)            AS Invoice_Qty,   -- FIX 2
           CAST(SUM(CASE WHEN [Type] = 'RET' THEN ABS(ISNULL(UnitQty, 0)) ELSE 0 END) AS DECIMAL(18,4))
               / NULLIF(CAST(MAX(I.Conversion) AS DECIMAL(18,4)), 0)            AS Return_Qty,    -- FIX 2
           CAST(SUM(ISNULL(UnitQty, 0)) AS DECIMAL(18,4))
               / NULLIF(CAST(MAX(I.Conversion) AS DECIMAL(18,4)), 0)            AS Net_Sales_Qty, -- FIX 2  (TARGET)
           CAST(SUM(ISNULL(FreeQty, 0)) AS DECIMAL(18,4))
               / NULLIF(CAST(MAX(I.Conversion) AS DECIMAL(18,4)), 0)            AS Free_Qty,      -- FIX 2
           SUM(ISNULL(NetAmount, 0))                                            AS Value
    FROM [DW].[dbo].[FactSales] s
    INNER JOIN [DW].[dbo].[dimitem] I ON s.ItemId = I.id
    WHERE [Date] >= @FirstMonth AND [Date] < @CurrentMonthStart                          -- FIX 1
      AND DistributionChannel <> 33
    GROUP BY DATEFROMPARTS(YEAR([Date]), MONTH([Date]), 1), s.ItemId
),
-- 5. Primary sales
PrimarySales AS (
    SELECT DATEFROMPARTS(YEAR([Date]), MONTH([Date]), 1) AS Month_Start, ItemId,
           SUM(ISNULL(UnitQty, 0)) AS Primary_Sales_Qty
    FROM [DW].[dbo].[FactPrimarySales]
    WHERE [Date] >= @FirstMonth AND [Date] < @CurrentMonthStart                          -- FIX 1
      AND DistributionChannel <> 33
    GROUP BY DATEFROMPARTS(YEAR([Date]), MONTH([Date]), 1), ItemId
),
-- 6. SAP month-end stock -> next month's opening stock
SAPStock AS (
    SELECT DATEADD(MONTH, 1, DATEFROMPARTS(YEAR(CAST([Month] AS DATE)), MONTH(CAST([Month] AS DATE)), 1)) AS Stock_Applicable_Month,
           ProductCode AS ItemCode,
           SUM(ISNULL(Qty, 0))                  AS Available_Primary_Inventory_Qty,
           SUM(ISNULL(BlockedStock, 0))         AS Blocked_Stock_Qty,
           SUM(ISNULL(StockInQtyInspection, 0)) AS Inspection_Stock_Qty
    FROM [DW].[dbo].[SAPMonthEnd]
    WHERE [Month] >= DATEADD(MONTH, -1, @FirstMonth)
      AND StorageLocation NOT IN (3112,3113,3115,3118,3120,3122,3127,3124,
                                  3136,3137,3242,3243,3245,3248,3254,3139)
    GROUP BY DATEADD(MONTH, 1, DATEFROMPARTS(YEAR(CAST([Month] AS DATE)), MONTH(CAST([Month] AS DATE)), 1)), ProductCode
),
-- 7. Distributor month-end stock -> next month's opening stock
DistributorStock AS (
    SELECT DATEADD(MONTH, 1, DATEFROMPARTS(YEAR(CAST([Month] AS DATE)), MONTH(CAST([Month] AS DATE)), 1)) AS Stock_Applicable_Month,
           ItemId, SUM(ISNULL(UnitQty, 0)) AS Distributor_Inventory_Qty
    FROM [DW].[dbo].[FactMonthEndStock]
    WHERE [Month] >= DATEADD(MONTH, -1, @FirstMonth)
    GROUP BY DATEADD(MONTH, 1, DATEFROMPARTS(YEAR(CAST([Month] AS DATE)), MONTH(CAST([Month] AS DATE)), 1)), ItemId
),
-- 8. Product master
Product AS (
    SELECT Id, Code, Agency,
           CASE WHEN Status = 'Active' THEN 1
                WHEN Status = 'To be discontinued' THEN 2
                WHEN Status = 'Temporarily Discontinued' THEN 3 ELSE 4 END AS Statusnumber  -- current status only; not used as a model feature
    FROM [DW].[dbo].[dimitem]
    WHERE Category IN ('Pharmaceuticals', 'Veterinary', 'OTC')
)
-- 9. Final dataset
SELECT
    bg.Month_Start AS [Month], bg.[Year], bg.MonthNo,
    p.Code AS ItemCode, p.Statusnumber,
    ISNULL(ss.Net_Sales_Qty, 0) AS Net_Sales_Qty,                                        -- TARGET
    ISNULL(ss.Invoice_Qty, 0)   AS Invoice_Qty,
    ISNULL(ss.Return_Qty, 0)    AS Return_Qty,
    ISNULL(ss.Free_Qty, 0)      AS Free_Qty,
    ISNULL(ss.Value, 0)         AS Value,
    CASE WHEN ISNULL(ss.Invoice_Qty, 0) > 0
         THEN ISNULL(ss.Return_Qty, 0) / ss.Invoice_Qty ELSE 0 END AS Return_Rate,
    ISNULL(ps.Primary_Sales_Qty, 0) AS Primary_Sales_Qty,
    ISNULL(st.Available_Primary_Inventory_Qty, 0) AS Available_Primary_Inventory_Qty,
    ISNULL(st.Blocked_Stock_Qty, 0)               AS Blocked_Stock_Qty,
    ISNULL(st.Inspection_Stock_Qty, 0)            AS Inspection_Stock_Qty,
    ISNULL(st.Available_Primary_Inventory_Qty, 0) + ISNULL(st.Blocked_Stock_Qty, 0)
        + ISNULL(st.Inspection_Stock_Qty, 0)      AS Total_Primary_Inventory_Qty,
    ISNULL(ds.Distributor_Inventory_Qty, 0)       AS Distributor_Inventory_Qty,
    CASE WHEN ISNULL(ss.Free_Qty, 0) > 0 THEN 1 ELSE 0 END AS Bonus_Flag,
    CASE WHEN ISNULL(st.Available_Primary_Inventory_Qty, 0) <= 0 THEN 1 ELSE 0 END AS Supply_Constraint_Flag,
    CASE WHEN ISNULL(ss.Invoice_Qty, 0) > 0 AND ISNULL(ps.Primary_Sales_Qty, 0) = 0 THEN 1 ELSE 0 END AS Distributor_Buffer_Flag,
    (bg.[Year] * 100 + bg.MonthNo) AS Time_Index
FROM BaseGrid bg
INNER JOIN Product p          ON bg.ItemId = p.Id
LEFT JOIN SecondarySales ss   ON bg.Month_Start = ss.Month_Start AND bg.ItemId = ss.ItemId
LEFT JOIN PrimarySales ps     ON bg.Month_Start = ps.Month_Start AND bg.ItemId = ps.ItemId
LEFT JOIN SAPStock st         ON bg.Month_Start = st.Stock_Applicable_Month AND p.Code = st.ItemCode
LEFT JOIN DistributorStock ds ON bg.Month_Start = ds.Stock_Applicable_Month AND bg.ItemId = ds.ItemId
ORDER BY bg.[Year], bg.MonthNo, p.Code;
