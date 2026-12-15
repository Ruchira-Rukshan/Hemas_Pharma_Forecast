# backend/services/horizon_service.py ---> 📂 File I/O + routing for M+1..M+6 horizon
#
# Responsibility:
#   - Build/load the M+1..M+6 demand forecast (horizon_forecast_engine)
#   - Load the M+1 inventory snapshot (reuses risk_engine's snapshot via
#     risk_service, OR can load Inventory.xlsx independently — see
#     load_horizon_inventory_snapshot)
#   - Load pending supply (ToBeGRN / Pending POs)
#   - Call horizon_inventory_engine for the M+1..M+6 projection
#   - Save risk_horizon_latest.csv, route to the Horizon page
#
# NO business logic here — projection math lives in
# engines/horizon_inventory_engine.py, M+2..M+6 demand logic lives in
# engines/horizon_forecast_engine.py.

import os
from datetime import datetime
import pandas as pd
from engines import horizon_inventory_engine
from engines.horizon_forecast_engine import build_horizon_forecast_table

from services.forecast_service import (
    OUTPUT_DIR,
    LOG_DIR,
    BACKEND_DATA_DIR,
)
from services.risk_service import (
    BASE_SNAPSHOT_PATH,
    load_risk_base_snapshot,
    append_risk_run_log,
    _normalize_itemcode,
)

from engines.risk_orchestrator import build_inventory_snapshot

PROJECT_ROOT = os.path.dirname(os.path.dirname(BACKEND_DATA_DIR))
RAW_DATA_DIR = os.path.join(PROJECT_ROOT, "data")

SUPPLY_XLSX_PATH = os.path.join(RAW_DATA_DIR, "ToBeGRN.xlsx")

RISK_HORIZON_LATEST_PATH = os.path.join(OUTPUT_DIR, "risk_horizon_latest.csv")
FORECAST_HORIZON_LATEST_PATH = os.path.join(OUTPUT_DIR, "forecast_horizon_latest.csv")
FORECAST_HORIZON_HISTORY_PATH = os.path.join(LOG_DIR, "forecast_horizon_history.csv")


# ============================================================
# RAW LOADERS — pending supply / POs
# ============================================================
def load_upcoming_supply() -> pd.DataFrame:
    """
    Raw GRN / upcoming supply (Pending POs / ToBeGRN) loader.

    Source: data/ToBeGRN.xlsx, sheet = ToBeGRN
    Returns raw columns (ItemCode, OpenQty, DeliveryDate, ...).
    Normalization happens in horizon_inventory_engine.prepare_supply_df().
    """
    empty_cols = ["ItemCode", "OpenQty", "DeliveryDate"]
    if not os.path.exists(SUPPLY_XLSX_PATH):
        return pd.DataFrame(columns=empty_cols)

    df = pd.read_excel(SUPPLY_XLSX_PATH, sheet_name="ToBeGRN")
    if df.empty:
        return pd.DataFrame(columns=empty_cols)
    return df


# ============================================================
# INVENTORY SNAPSHOT FOR HORIZON
#
# Default: reuse the M+1 snapshot built by risk_service (shared opening
# stock basis between Inventory page and Horizon page).
#
# If horizon should load Inventory.xlsx independently in future (e.g.
# a different cut/timing of stock data), swap the body of this function
# to call load_inventory_workbook() + risk_engine.build_inventory_risk_snapshot()
# directly with its own runtime context.
# ============================================================
def load_horizon_inventory_snapshot(rebuild: bool = True) -> pd.DataFrame:
    if rebuild or not os.path.exists(BASE_SNAPSHOT_PATH):
        build_inventory_snapshot()
    return load_risk_base_snapshot()


# ============================================================
# LIVE STOCK + DELIVERIES (default source, same as the supply exception list)
#
# Opening stock = sales.csv opening-stock columns of the first forecast month
# (warehouse available + QC -> Primary_Trade_Qty, distributor -> Distributor_Trade_Qty).
# Deliveries = receipts booked in the first month (PrimaryGRN.csv) + confirmed pending
# deliveries (ToBeGRNs.csv) in their due month; overdue -> second month.
# HORIZON_STOCK_SOURCE=inventory_xlsx switches back to Inventory.xlsx + ToBeGRN.xlsx.
# ============================================================
HORIZON_STOCK_SOURCE = os.environ.get("HORIZON_STOCK_SOURCE", "live").strip().lower()


def load_live_inventory_and_supply(forecast_horizon_df: pd.DataFrame):
    """Returns (inventory_df, supply_df, info) in the shapes horizon_inventory_engine expects."""
    from Forecast_Net.data_prep import load_sales
    from Forecast_Net.live_stock import arrivals, opening_stock, stock_status

    months = sorted(forecast_horizon_df["Forecast_Month"].astype(str).str[:7].unique())
    items = sorted(pd.to_numeric(forecast_horizon_df["ItemCode"], errors="coerce").dropna().astype(int).unique())
    sales = load_sales()
    st = opening_stock(sales, months[0], items)
    arr, _, snap = arrivals(months, items)

    inventory_df = pd.DataFrame({
        "ItemCode": [str(i) for i in st.index],
        "Distributor_Trade_Qty": st["Start_Distributor"].to_numpy(),
        "Primary_Trade_Qty": st["Start_WH"].to_numpy(),
        "Base_Month": months[0],
    })
    long = arr.stack().rename("Incoming_Qty").reset_index()
    long.columns = ["ItemCode", "slot", "Incoming_Qty"]
    long = long[long["Incoming_Qty"] > 0]
    supply_df = pd.DataFrame({
        "ItemCode": long["ItemCode"].astype(str).to_numpy(),
        "Incoming_Qty": long["Incoming_Qty"].to_numpy(),
        "Expected_Arrival_Month": [months[int(k)] for k in long["slot"]],
        "Status": ["BOOKED_OR_CONFIRMED"] * len(long),
    })
    info = dict(stock_status(sales, months[0]), stock_source="live",
                deliveries_source="PrimaryGRN.csv + ToBeGRNs.csv", tobegrn_snapshot=str(snap.date()))
    return inventory_df, supply_df, info


# ============================================================
# FORECAST HORIZON (M+1..M+6) — save / load
# ============================================================
def save_forecast_horizon_latest(df: pd.DataFrame) -> str:
    df.to_csv(FORECAST_HORIZON_LATEST_PATH, index=False)
    return FORECAST_HORIZON_LATEST_PATH


def append_forecast_horizon_history(df: pd.DataFrame) -> str:
    if os.path.exists(FORECAST_HORIZON_HISTORY_PATH):
        existing = pd.read_csv(FORECAST_HORIZON_HISTORY_PATH)
        df = pd.concat([existing, df], ignore_index=True)
    df.to_csv(FORECAST_HORIZON_HISTORY_PATH, index=False)
    return FORECAST_HORIZON_HISTORY_PATH


def load_forecast_horizon_latest() -> pd.DataFrame:
    if not os.path.exists(FORECAST_HORIZON_LATEST_PATH):
        raise FileNotFoundError("forecast_horizon_latest.csv not found.")
    return pd.read_csv(FORECAST_HORIZON_LATEST_PATH)


def load_forecast_horizon_history() -> pd.DataFrame:
    if not os.path.exists(FORECAST_HORIZON_HISTORY_PATH):
        raise FileNotFoundError("forecast_horizon_history.csv not found.")
    return pd.read_csv(FORECAST_HORIZON_HISTORY_PATH)


# ============================================================
# FORECAST HORIZON PIPELINE (M+2..M+6 rule-based)
# ============================================================
def run_horizon_forecast_pipeline(
    forecast_df: pd.DataFrame,
    history_df: pd.DataFrame,
    horizon_months: int = 6,
):
    """
    Build M+1 to M+6 forecast horizon.
        M+1        comes from forecast_latest.csv (AI champion model).
        M+2..M+6   comes from horizon_forecast_engine (rule-based).
    """
    try:
        if forecast_df is None or forecast_df.empty:
            return {
                "ok": False,
                "error": "forecast_df is empty. Export forecast_latest.csv first."
            }, 400

        run_id = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        run_date = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

        forecast_df = forecast_df.copy()
        forecast_df["ItemCode"] = _normalize_itemcode(forecast_df["ItemCode"])

        forecast_horizon_df = build_horizon_forecast_table(
            forecast_df=forecast_df,
            history_df=history_df,
            horizon_months=horizon_months,
        )

        forecast_horizon_df["Run_ID"] = run_id
        forecast_horizon_df["Run_Date"] = run_date

        history_base_month = None
        if (
            history_df is not None
            and not history_df.empty
            and {"Year", "Month_Number"}.issubset(history_df.columns)
        ):
            latest_actual = history_df.sort_values(["Year", "Month_Number"]).iloc[-1]
            history_base_month = f"{int(latest_actual['Year']):04d}-{int(latest_actual['Month_Number']):02d}"

        forecast_horizon_df["History_Base_Month"] = history_base_month

        latest_path = save_forecast_horizon_latest(forecast_horizon_df)
        history_path = append_forecast_horizon_history(forecast_horizon_df)

        return {
            "ok": True,
            "message": "Forecast horizon generated successfully.",
            "rows": int(len(forecast_horizon_df)),
            "latest_path": latest_path,
            "history_path": history_path,
            "history_base_month": history_base_month,
        }, 200

    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
        }, 500


# ============================================================
# HORIZON RISK PIPELINE (M+1..M+6, physical stock + pending supply)
# ============================================================
def run_horizon_risk_pipeline():
    """
    Build 6-month inventory/risk horizon.

    Uses:
        forecast_horizon_latest.csv  (M+1..M+6 forecast; Demand_Qty drives the projection)
        live (default): sales.csv opening stock + PrimaryGRN.csv / ToBeGRNs.csv
                        (Forecast_Net/live_stock.py, same inputs as the supply exception list)
        HORIZON_STOCK_SOURCE=inventory_xlsx: risk_base_snapshot (Inventory.xlsx) + ToBeGRN.xlsx

    Creates:
        risk_horizon_latest.csv
    """
    if not os.path.exists(FORECAST_HORIZON_LATEST_PATH):
        return {
            "ok": False,
            "error": "forecast_horizon_latest.csv not found. Run /forecast/export_horizon first."
        }

    # Forecast -> stock-out contract (Forecast_Net/stockout_link.py): refuse a stale, mixed or
    # demand-less forecast instead of projecting stock with it. STOCKOUT_CONTRACT=off skips the check.
    forecast_horizon_df = pd.read_csv(FORECAST_HORIZON_LATEST_PATH)
    contract = {"checked": False}
    if os.environ.get("STOCKOUT_CONTRACT", "on").lower() != "off":
        from Forecast_Net.stockout_link import ContractError, check_forecast_for_stockout
        try:
            contract = dict(check_forecast_for_stockout(forecast_horizon_df), checked=True)
        except ContractError as e:
            return {"ok": False, "error": f"forecast not usable for stock-out projection: {e}"}

    try:
        if HORIZON_STOCK_SOURCE == "inventory_xlsx":
            inventory_df = load_horizon_inventory_snapshot(rebuild=True)
            supply_df = horizon_inventory_engine.prepare_supply_df(load_upcoming_supply())
            stock_info = {"stock_source": "inventory_xlsx", "deliveries_source": "ToBeGRN.xlsx"}
        else:
            inventory_df, supply_df, stock_info = load_live_inventory_and_supply(forecast_horizon_df)

        inventory_df["ItemCode"] = _normalize_itemcode(inventory_df["ItemCode"])
        forecast_horizon_df["ItemCode"] = _normalize_itemcode(forecast_horizon_df["ItemCode"])

        inventory_skus = set(inventory_df["ItemCode"].astype(str).unique())
        forecast_skus = set(forecast_horizon_df["ItemCode"].astype(str).unique())

        alignment = {
            "inventory_skus": len(inventory_skus),
            "forecast_skus": len(forecast_skus),
            "missing_forecast_sku_count": len(inventory_skus - forecast_skus),
            "missing_inventory_sku_count": len(forecast_skus - inventory_skus),
            "missing_forecast_skus_sample": sorted(list(inventory_skus - forecast_skus))[:20],
            "missing_inventory_skus_sample": sorted(list(forecast_skus - inventory_skus))[:20],
        }

        horizon_df = horizon_inventory_engine.build_horizon_projection_table(
            inventory_df=inventory_df,
            forecast_horizon_df=forecast_horizon_df,
            supply_df=supply_df,
            horizon_months=6,
        )
        horizon_df.to_csv(RISK_HORIZON_LATEST_PATH, index=False)

        supply_skus = int(supply_df["ItemCode"].nunique()) if not supply_df.empty else 0
        supply_total = float(supply_df["Incoming_Qty"].sum()) if not supply_df.empty else 0.0
        
        run_row = {
            "Run_ID": datetime.utcnow().strftime("%Y%m%d%H%M%S"),
            "Run_Date": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            "Run_Type": "HORIZON_RISK_6M",
            "Rows_Exported": int(len(horizon_df)),
            "Base_Snapshot_Path": BASE_SNAPSHOT_PATH,
            "Forecast_Horizon_Path": FORECAST_HORIZON_LATEST_PATH,
            "Risk_Output_Path": RISK_HORIZON_LATEST_PATH,
            "Supply_SKUs_Used": supply_skus,
            "Supply_Total_Qty": supply_total,
        }
        append_risk_run_log(run_row)

        return {
            "ok": True,
            "message": "Horizon risk generated successfully.",
            "rows": int(len(horizon_df)),
            "path": RISK_HORIZON_LATEST_PATH,
            "base_rows": int(len(inventory_df)),
            "forecast_horizon_rows": int(len(forecast_horizon_df)),
            "alignment": alignment,
            "supply_skus_with_incoming": supply_skus,
            "supply_total_incoming_qty": supply_total,
            "forecast_contract": contract,
            "stock_inputs": stock_info,
            "projection_basis": str(horizon_df["Projection_Basis"].iloc[0]) if len(horizon_df) else None,
        }

    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
        }


def get_horizon_results() -> pd.DataFrame:
    """Load risk_horizon_latest.csv for the Horizon page route (item-wise;
    kept for internal use / backward compatibility)."""
    if not os.path.exists(RISK_HORIZON_LATEST_PATH):
        return pd.DataFrame()
    return pd.read_csv(RISK_HORIZON_LATEST_PATH)


# ============================================================
# AGENCY-WISE INVENTORY PROJECTION (business change 5)
#
# The Inventory Projection page moves from ITEM-wise to AGENCY-wise:
# the SAME projection rows (risk_horizon_latest.csv, unchanged logic)
# are aggregated per agency — quantity columns are SUMMED across every
# SKU of the agency for each horizon month. Agency mapping comes from
# the master SKU list (sku_master_full.csv). No projection math changes.
# ============================================================
def get_horizon_results_by_agency() -> pd.DataFrame:
    df = get_horizon_results()
    if df.empty or "ItemCode" not in df.columns:
        return df

    # Lazy import to avoid any service-load-order issues
    from services.sku_master_service import load_sku_master_full

    df = df.copy()
    df["ItemCode"] = _normalize_itemcode(df["ItemCode"])

    try:
        master_df = load_sku_master_full()
    except Exception:
        master_df = pd.DataFrame()

    if master_df is not None and not master_df.empty and "ProductCode" in master_df.columns:
        m = master_df.copy()
        m["ProductCode"] = m["ProductCode"].astype(str).str.strip()
        m = m.drop_duplicates(subset=["ProductCode"])
        df = df.merge(
            m[["ProductCode", "Agency", "AgencyCode"]].rename(
                columns={"ProductCode": "ItemCode"}
            ),
            on="ItemCode",
            how="left",
        )
    else:
        df["Agency"] = None
        df["AgencyCode"] = None

    df["Agency"] = df["Agency"].fillna("UNMAPPED").astype(str).str.strip()
    df["AgencyCode"] = df["AgencyCode"].fillna("").astype(str).str.strip()

    # Group keys: agency + whatever horizon/month labels the file carries
    group_keys = ["Agency"]
    for c in ["Horizon", "Forecast_Month", "Month", "Base_Month"]:
        if c in df.columns:
            group_keys.append(c)

    # SUM every numeric column (quantities, projections, gaps ...);
    # identifiers and text columns are dropped from the aggregate view.
    exclude = set(group_keys) | {"ItemCode", "AgencyCode"}
    numeric_cols = [
        c for c in df.columns
        if c not in exclude and pd.api.types.is_numeric_dtype(df[c])
    ]

    agg = df.groupby(group_keys, as_index=False).agg(
        **{c: (c, "sum") for c in numeric_cols},
        SKU_Count=("ItemCode", "nunique"),
        AgencyCode=("AgencyCode", "first"),
    )

    # Risk-level mix per agency (counts), if the projection carries one —
    # the per-item classification logic itself is unchanged. A worst-case
    # agency-level label is also derived (SHORT_STOCK if ANY item of the
    # agency is short) purely for display badges.
    def _worst_case(series: pd.Series) -> str:
        vals = set(series.dropna().astype(str))
        if "SHORT_STOCK" in vals:
            return "SHORT_STOCK"
        if "ENOUGH_STOCK" in vals:
            return "ENOUGH_STOCK"
        return sorted(vals)[0] if vals else ""

    for status_col in ["Risk_Level", "M1_Stock_Status"]:
        if status_col in df.columns:
            counts = (
                df.groupby(group_keys)[status_col]
                .value_counts()
                .unstack(fill_value=0)
                .add_prefix(f"{status_col}_")
                .add_suffix("_Count")
                .reset_index()
            )
            agg = agg.merge(counts, on=group_keys, how="left")
            worst = (
                df.groupby(group_keys)[status_col]
                .apply(_worst_case)
                .reset_index(name=status_col)
            )
            agg = agg.merge(worst, on=group_keys, how="left")

    # Count of short-stock items per agency-month for the UI
    if "Risk_SHORT_STOCK_Count" not in agg.columns and "Risk_Level_SHORT_STOCK_Count" in agg.columns:
        agg["Short_Item_Count"] = agg["Risk_Level_SHORT_STOCK_Count"]

    sort_cols = [c for c in ["Agency", "Horizon"] if c in agg.columns]
    return agg.sort_values(sort_cols).reset_index(drop=True)