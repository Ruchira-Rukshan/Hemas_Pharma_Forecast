# backend/engines/horizon_inventory_engine.py ---> 🧠 M+1..M+6 horizon projection logic
#
# Responsibility: project SKU-level stock forward across M+1..M+6 using
#   - Opening stock (physically available primary inventory, M+1 basis)
#   - Pending PO / GRN (ToBeGRN) supply arriving in each horizon month
#   - M+1..M+6 forecast quantity (from horizon_forecast_engine)
#
# This is the Horizon page's engine — it differs from risk_engine (M+1,
# Inventory page) by INCLUDING pending supply and projecting 6 months
# instead of 1.
#
# Calculation details (allocation order, risk thresholds, multi-bucket
# coverage, etc.) are placeholders for now and will be refined later.
# NO FILE I/O HERE — inputs are DataFrames passed in by horizon_service.

from __future__ import annotations

from typing import Optional

import pandas as pd


# ============================================================
# BASIC HELPERS
# ============================================================
def normalize_itemcode(series: pd.Series) -> pd.Series:
    return (
        series.astype(str)
        .str.strip()
        .str.replace(r"\.0$", "", regex=True)
    )


def safe_numeric(val, default=0.0):
    try:
        if isinstance(val, (pd.Series, pd.Index)):
            return pd.to_numeric(val, errors="coerce").fillna(default)
        num = float(val)
        return default if pd.isna(num) else num
    except Exception:
        return default


def safe_datetime(series) -> pd.Series:
    return pd.to_datetime(series, errors="coerce")


def month_add(month_label: str, n: int) -> str:
    y, m = map(int, str(month_label).split("-"))
    m += n
    y += (m - 1) // 12
    m = ((m - 1) % 12) + 1
    return f"{y:04d}-{m:02d}"


# ============================================================
# PENDING SUPPLY (ToBeGRN / Pending POs) — NORMALIZATION
# ============================================================
def prepare_supply_df(raw_supply_df: pd.DataFrame) -> pd.DataFrame:
    """
    Normalize the raw ToBeGRN / Pending PO sheet into a standard shape:

        ItemCode | Incoming_Qty | Expected_Arrival_Month | Status

    Expected raw columns: ItemCode, OpenQty, DeliveryDate
    (status/PO metadata columns are ignored for now — placeholder for
    future PO-number-level tracking).
    """
    cols = ["ItemCode", "Incoming_Qty", "Expected_Arrival_Month", "Status"]

    if raw_supply_df is None or raw_supply_df.empty:
        return pd.DataFrame(columns=cols)

    df = raw_supply_df.copy()

    required = {"ItemCode", "OpenQty", "DeliveryDate"}
    if not required.issubset(df.columns):
        return pd.DataFrame(columns=cols)

    df["ItemCode"] = normalize_itemcode(df["ItemCode"])
    df["Incoming_Qty"] = safe_numeric(df["OpenQty"], 0.0).clip(lower=0)
    df["DeliveryDate"] = safe_datetime(df["DeliveryDate"])
    df["Expected_Arrival_Month"] = df["DeliveryDate"].dt.strftime("%Y-%m")
    df["Status"] = "TO_BE_GRN"

    return df[cols]


def get_incoming_qty(supply_df: pd.DataFrame, item_code: str, month_label: str) -> float:
    """
    Total incoming (pending PO/GRN) quantity for a SKU arriving in a
    given month (Expected_Arrival_Month == month_label).
    """
    if supply_df is None or supply_df.empty:
        return 0.0
    rows = supply_df[
        (supply_df["ItemCode"] == str(item_code))
        & (supply_df["Expected_Arrival_Month"].astype(str) == str(month_label))
    ]
    if rows.empty:
        return 0.0
    return float(rows["Incoming_Qty"].sum())


# ============================================================
# RISK CLASSIFICATION (placeholder thresholds — refine later)
# ============================================================
def allocate_supply(opening_stock: float, incoming_supply: float) -> float:
    """Opening stock + incoming supply, floored at 0."""
    return max(0.0, float(opening_stock) + float(incoming_supply))


def classify_month_risk(closing_stock: float) -> str:
    """
    Placeholder risk classification for horizon months.
        closing_stock <= 0    -> STOCKOUT
        closing_stock <= 100  -> HIGH_RISK
        closing_stock <= 500  -> MEDIUM_RISK
        else                  -> SAFE
    """
    if closing_stock <= 0:
        return "STOCKOUT"
    if closing_stock <= 100:
        return "HIGH_RISK"
    if closing_stock <= 500:
        return "MEDIUM_RISK"
    return "SAFE"


# ============================================================
# OPENING STOCK
# ============================================================
def get_opening_stock(inventory_row: pd.Series) -> float:
    """
    Opening stock for the M+1 horizon start.

    Placeholder: uses physically available primary inventory
    (Primary_NoRisk_Qty + Primary_ShortExp_Qty, i.e. Primary_Trade_Qty,
    from risk_engine's snapshot — falls back to
    Available_Primary_Inventory_Qty if present for backward compat).
    """
    if "Available_Primary_Inventory_Qty" in inventory_row.index:
        return float(inventory_row.get("Available_Primary_Inventory_Qty", 0) or 0)
    return float(inventory_row.get("Primary_Trade_Qty", 0) or 0)


# ============================================================
# MAIN BUILD — M+1..M+6 horizon projection
# ============================================================
def build_horizon_projection_table(
    inventory_df: pd.DataFrame,
    forecast_horizon_df: pd.DataFrame,
    supply_df: Optional[pd.DataFrame] = None,
    horizon_months: int = 6,
    demand_col: Optional[str] = None,
) -> pd.DataFrame:
    """
    Project SKU-level stock forward across M+1..M+6.

    Demand used for the projection: `Demand_Qty` (Forecast_Net demand forecast = what customers would
    buy if stock were available) when the forecast file has it, else `Forecast_Qty` (sales forecast;
    understates need for SKUs that were recently out of stock). Override with demand_col.
    Output keeps `Forecast_Qty` = sales forecast, adds `Demand_Qty` and `Projection_Basis`.

        - Opening stock: Trade stock (Distributor_Trade_Qty + Primary_Trade_Qty)
        - Supply: incoming PO/GRN for each month (if supply_df present)
        - Forecast: monthly projected demand
        - Closing stock = Opening + Supply - Forecast
        - Next month Opening = max(0, Closing stock)
        - Risk classification: ENOUGH_STOCK vs SHORT_STOCK across all 6 horizons
    """
    if inventory_df is None or inventory_df.empty:
        return pd.DataFrame()

    if forecast_horizon_df is None or forecast_horizon_df.empty:
        return pd.DataFrame()

    inv = inventory_df.copy()
    fc = forecast_horizon_df.copy()

    inv["ItemCode"] = normalize_itemcode(inv["ItemCode"])
    fc["ItemCode"] = normalize_itemcode(fc["ItemCode"])

    inv["Distributor_Trade_Qty"] = safe_numeric(inv.get("Distributor_Trade_Qty", 0), 0.0)
    inv["Primary_Trade_Qty"] = safe_numeric(inv.get("Primary_Trade_Qty", 0), 0.0)
    inv["Total_Trade_Stock"] = inv["Distributor_Trade_Qty"] + inv["Primary_Trade_Qty"]

    base_month_map = {}
    db_trade_map = {}
    wh_trade_map = {}
    opening_stock_map = {}

    for _, r in inv.iterrows():
        sku = str(r["ItemCode"])
        base_month_map[sku] = r.get("Base_Month", "")
        db_trade_map[sku] = float(r.get("Distributor_Trade_Qty", 0.0))
        wh_trade_map[sku] = float(r.get("Primary_Trade_Qty", 0.0))
        opening_stock_map[sku] = float(r.get("Total_Trade_Stock", 0.0))

    def _horizon_num(v):
        try:
            return int(str(v).replace("M+", ""))
        except Exception:
            return 999

    if demand_col is None:
        demand_col = "Demand_Qty" if "Demand_Qty" in fc.columns else "Forecast_Qty"
    if demand_col not in fc.columns:
        raise ValueError(f"forecast_horizon_df has no '{demand_col}' column")
    passthrough = [c for c in ("Lower_80", "Upper_80", "Reliability") if c in fc.columns]

    fc["Horizon_Num"] = fc["Horizon"].apply(_horizon_num)
    fc = fc.sort_values(["ItemCode", "Horizon_Num"]).reset_index(drop=True)

    rows = []
    for sku, grp in fc.groupby("ItemCode", sort=False):
        current_opening = opening_stock_map.get(sku, 0.0)
        base_m = base_month_map.get(sku, "")
        db_trade = db_trade_map.get(sku, 0.0)
        wh_trade = wh_trade_map.get(sku, 0.0)

        for _, r in grp.iterrows():
            h_num = int(r["Horizon_Num"])
            h_label = r["Horizon"]
            f_month = r["Forecast_Month"]
            sales_fc = float(safe_numeric(r.get("Forecast_Qty", 0.0), 0.0))
            demand = safe_numeric(r.get(demand_col, 0.0), 0.0)
            if isinstance(demand, pd.Series):
                demand = float(demand.iloc[0])
            else:
                demand = float(demand)

            # Check for incoming supply
            incoming = 0.0
            if supply_df is not None and not supply_df.empty:
                incoming = get_incoming_qty(supply_df, sku, f_month)

            total_available = current_opening + incoming
            fulfilled_demand = min(total_available, demand)
            unmet_demand = max(0.0, demand - total_available)
            closing_stock = total_available - demand
            proj_closing = round(closing_stock, 2)

            risk_level = "ENOUGH_STOCK" if proj_closing >= 0 else "SHORT_STOCK"

            rows.append({
                "ItemCode": sku,
                "Horizon": h_label,
                "Forecast_Month": f_month,
                "Forecast_Qty": round(sales_fc, 2),
                "Demand_Qty": round(demand, 2),
                "Projection_Basis": demand_col,
                **{c: r.get(c) for c in passthrough},
                "Base_Month": base_m,
                "Distributor_Trade_Qty": round(db_trade, 2) if h_num == 1 else 0.0,
                "Primary_Trade_Qty": round(wh_trade, 2) if h_num == 1 else 0.0,
                "Total_Trade_Stock": round(current_opening, 2),
                "M1_Stock_Status": risk_level if h_num == 1 else None,
                "PO_Qty": round(incoming, 2) if incoming > 0 else None,
                "PO_Arrival_Date": None,
                "GRN_Qty": None,
                "GRN_Clearance_Date": None,
                "Projected_Closing_Stock": proj_closing,
                "Risk_Level": risk_level,
                "Unmet_Demand": round(unmet_demand, 2),
            })

            # Roll forward closing stock to next month's opening stock (physical stock cannot be negative)
            current_opening = max(0.0, closing_stock)

    ordered_cols = [
        "ItemCode",
        "Horizon",
        "Forecast_Month",
        "Forecast_Qty",
        "Base_Month",
        "Distributor_Trade_Qty",
        "Primary_Trade_Qty",
        "Total_Trade_Stock",
        "M1_Stock_Status",
        "PO_Qty",
        "PO_Arrival_Date",
        "GRN_Qty",
        "GRN_Clearance_Date",
        "Projected_Closing_Stock",
        "Risk_Level",
        "Unmet_Demand",
        "Demand_Qty",
        "Projection_Basis",
    ] + passthrough

    res_df = pd.DataFrame(rows)
    for col in ordered_cols:
        if col not in res_df.columns:
            res_df[col] = None

    return res_df[ordered_cols].sort_values(["ItemCode", "Horizon"]).reset_index(drop=True)
