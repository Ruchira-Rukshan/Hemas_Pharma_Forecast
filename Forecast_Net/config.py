"""Single source of truth for the Net_Sales_Qty forecasting setup.

Change TARGET_COL here (or with the FORECAST_TARGET_COL environment variable)
and every part of Forecast_Net follows. Nothing else hardcodes the target.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# ---- data -------------------------------------------------------------------
# All inputs live under DATA_DIR (default: <repo>/data). On Databricks the run notebook reads
# the Unity Catalog tables into a working folder and points FORECAST_DATA_DIR at it.
DATA_DIR = Path(os.environ.get("FORECAST_DATA_DIR", ROOT / "data"))
RAW_SUPPLY_DIR = DATA_DIR / "raw_supply"
SALES_PATH = Path(os.environ.get("FORECAST_SALES_PATH", DATA_DIR / "sales.csv"))
FOCUS_PATH = Path(os.environ.get("FORECAST_FOCUS_PATH", DATA_DIR / "Master Data" / "FocusItemCodes.xlsx"))
# Products used to check a month has closed and to score the dev / final checks:
#   "active" (default) - products whose current status is Active (Statusnumber 1) in the sales feed
#   "file"             - the fixed list in FOCUS_PATH (the 728 products used up to 2026-12-21)
FOCUS_SOURCE = os.environ.get("FORECAST_FOCUS", "active").strip().lower()
AGENCY_MAP_PATH = Path(os.environ.get("FORECAST_AGENCY_MAP_PATH", DATA_DIR / "Master Data" / "Agency map.xlsx"))
TARGET_COL = os.environ.get("FORECAST_TARGET_COL", "Net_Sales_Qty")

# Columns that must exist in the sales extract.
REQUIRED_COLS = [
    "Year", "MonthNo", "ItemCode", TARGET_COL, "Invoice_Qty", "Return_Qty", "Free_Qty",
    "Primary_Sales_Qty", "Available_Primary_Inventory_Qty", "Distributor_Inventory_Qty",
    "Bonus_Flag", "Supply_Constraint_Flag", "Distributor_Buffer_Flag",
]

# Partial-month guard: the latest month is treated as NOT closed if its focus-SKU
# total is below this share of the median of the previous 6 months.
PARTIAL_MONTH_RATIO = 0.70

# Hold-out cap: no month after this is used to train, tune, build features or supply data.
# Later months may only be used as TEST actuals (`score --actuals <file>`). Decision 10 Dec 2026:
# November 2026 is a test month. Raise it (or set FORECAST_MAX_MONTH=0 for no cap) to roll forward.
MAX_TRAIN_MONTH = int(os.environ.get("FORECAST_MAX_MONTH", "202610") or 0)

# Month-end warehouse + distributor stock (from Databricks sales_forecast_input), built by
# `python -m Forecast_Net.month_end_stock`. Gives the month-end stock features, added to the
# frozen model on 15 Dec 2026 (EXPERIMENTS_DW_FEATURES_2026-12-15.md, experiment E1).
MONTH_END_STOCK_PATH = Path(os.environ.get("FORECAST_MONTH_END_STOCK_PATH", DATA_DIR / "month_end_stock.csv"))
MONTH_END_FEATURES = ["wh_end_r", "db_end_r", "stock_end_cover"]
# A forecast that uses these features refuses to run if fewer than this share of the
# products being forecast have month-end stock for the origin month (stale or missing file).
MIN_MONTH_END_COVERAGE = 0.80

# ---- experiment design ------------------------------------------------------
HORIZONS = (1, 2, 3, 4, 5, 6)
FINAL_CHECK_CUTOFF = 202607          # honest holdout: train <= Jul-2026, score Aug..Oct
DEV_ORIGINS = [202507, 202508, 202509, 202510, 202511, 202512,
               202601, 202602, 202603, 202604, 202605, 202606]
MIN_TRAIN_HISTORY = 6                # anchor rows need >= 6 months of history

# Candidate model configs compared in dev mode. The winner is frozen into
# outputs/selected_config.json and reused unchanged by final and production.
CANDIDATES = {
    "lgbm_a": dict(learning_rate=0.03, num_leaves=31, min_data_in_leaf=50, rounds=600,
                   extra_features=MONTH_END_FEATURES, extra_features_max_h=2),
    "lgbm_b": dict(learning_rate=0.03, num_leaves=15, min_data_in_leaf=100, rounds=800,
                   extra_features=MONTH_END_FEATURES, extra_features_max_h=2),
    "lgbm_c": dict(learning_rate=0.05, num_leaves=63, min_data_in_leaf=30, rounds=400,
                   extra_features=MONTH_END_FEATURES, extra_features_max_h=2),
}
BLEND_WEIGHTS = (1.0, 0.8, 0.6, 0.5)   # weight on the model; rest goes to MA3
SEED = 7

# ---- scope ------------------------------------------------------------------
# Training uses ALL focus SKUs (selecting training rows by today's status would leak the future).
# Reporting, scoring, Excel exports, the exception list and the dashboard publish cover ACTIVE SKUs only
# (Statusnumber == 1 in sales.csv). Set FORECAST_ACTIVE_ONLY=0 to switch back.
ACTIVE_ONLY = os.environ.get("FORECAST_ACTIVE_ONLY", "1") == "1"
# Production scope: "active" = every Active product that sold in the last 12 months (Forecast_Net/scope.py);
# "focus" = old FocusItemCodes.xlsx list. dev / final always use the focus list (validated runs).
SCOPE = os.environ.get("FORECAST_SCOPE", "active").strip().lower()

# ---- outputs ----------------------------------------------------------------
OUTPUT_ROOT = Path(os.environ.get("FORECAST_NET_OUTPUT", ROOT / "Forecast_Net" / "outputs"))
# Frozen model settings. On Databricks these are read from the Git folder (single source of truth).
SELECTED_CONFIG = Path(os.environ.get("FORECAST_SELECTED_CONFIG", OUTPUT_ROOT / "selected_config.json"))
YOUNG_INTERVALS_PATH = Path(os.environ.get("FORECAST_YOUNG_INTERVALS", OUTPUT_ROOT / "young_intervals.json"))
