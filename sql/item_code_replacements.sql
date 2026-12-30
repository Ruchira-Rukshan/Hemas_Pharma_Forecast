-- =====================================================================================
-- Item code replacements: find old -> new code pairs (candidates for the business to confirm).
--
-- SAP has no old -> new link (pharma_gold.sfa.dim_product.OldCode is empty for every product),
-- but a replacement item gets the old item's name with "NEW" added:
--     608134 SUSTAGEN PWDVAN 400G       -> 612941 SUSTAGEN PWDVAN 400G - NEW
--     603203 Gaviscon Oral Suspension 200ml Bottle -> 613066 Gaviscon Oral Suspension 200ml Bottl-New
-- This query finds such pairs in dimitem (same agency) and shows when each code sold, so a
-- planner can tick each pair quickly. Run it in the SQL editor and download the result.
--
-- match_type
--   exact name + NEW   name is identical apart from "NEW"                       -> almost certain
--   short name + NEW   new name is the old name cut by 1-2 letters ("Bottl")   -> almost certain
--   Promo packs ("RS 500/- OFF"), tender codes ("-T") and look-alike names are NOT matched.
-- status
--   switched           the old code has stopped selling
--   both selling       old stock is still being sold alongside the new code (normal during a switch)
--   new not sold yet / old never sold   check with the planner
-- =====================================================================================
WITH items AS (
  SELECT
    try_cast(Code AS INT)                                                   AS code,
    Name                                                                    AS name,
    AgencyId,
    Agency,
    regexp_replace(upper(Name), '[^A-Z0-9]', '')                            AS norm,
    upper(trim(Name)) RLIKE '(-|\\s|\\(|^)NEW\\)?$'                         AS is_new,
    regexp_replace(regexp_replace(upper(trim(Name)), '[-\\s(]*NEW\\)?$', ''), '[^A-Z0-9]', '') AS base
  FROM pharma_gold.default.dimitem
  WHERE try_cast(Code AS INT) IS NOT NULL AND Name IS NOT NULL
),
sales AS (
  SELECT
    CAST(itemcode AS INT)                                                   AS code,
    min(CASE WHEN Net_Sales_Qty > 0 THEN Time_Index END)                    AS first_sale,
    max(CASE WHEN Net_Sales_Qty > 0 THEN Time_Index END)                    AS last_sale,
    round(sum(Net_Sales_Qty), 0)                                            AS total_sales
  FROM pharma_test.frctest.sales_forecast_input_v2
  GROUP BY CAST(itemcode AS INT)
),
pairs AS (
  SELECT o.code AS old_code, o.name AS old_name, n.code AS new_code, n.name AS new_name, n.Agency,
         CASE WHEN o.norm = n.base THEN 'exact name + NEW' ELSE 'short name + NEW' END AS match_type
  FROM items n
  JOIN items o
    ON o.AgencyId = n.AgencyId AND NOT o.is_new AND o.code <> n.code
   AND NOT upper(trim(o.name)) RLIKE '[-\\s]T$'                           -- tender codes ("...-T")
   AND (o.norm = n.base
        OR (length(n.base) >= 10 AND startswith(o.norm, n.base) AND length(o.norm) - length(n.base) <= 2))
  WHERE n.is_new AND length(n.base) > 0
),
latest AS (SELECT max(last_sale) AS ym FROM sales)
SELECT
  p.match_type, p.Agency, p.old_code, p.old_name, p.new_code, p.new_name,
  so.first_sale AS old_first_sale, so.last_sale AS old_last_sale, so.total_sales AS old_total_sales,
  sn.first_sale AS new_first_sale, sn.last_sale AS new_last_sale, sn.total_sales AS new_total_sales,
  CASE WHEN sn.first_sale IS NULL THEN 'new not sold yet'
       WHEN so.last_sale IS NULL  THEN 'old never sold'
       WHEN so.last_sale < date_format(add_months(to_date(l.ym, 'yyyyMM'), -1), 'yyyyMM') THEN 'switched'
       ELSE 'both selling' END                                              AS status
FROM pairs p
LEFT JOIN sales so ON so.code = p.old_code
LEFT JOIN sales sn ON sn.code = p.new_code
CROSS JOIN latest l
ORDER BY p.match_type, p.Agency, p.new_name;
