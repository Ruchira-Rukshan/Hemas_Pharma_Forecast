# backend/config.py
"""
Central configuration for Hemas Pharma Stockout & Forecasting System.
All paths and runtime settings are resolved dynamically relative to PROJECT_ROOT,
with optional environment variable overrides.
"""

import os
from pathlib import Path

# Resolve base directories
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

# Server runtime settings
PORT = int(os.environ.get("PORT", 5001))
HOST = os.environ.get("HOST", "127.0.0.1")
DEBUG = os.environ.get("DEBUG", "True").lower() in ("true", "1", "yes")

# Base data directories
DATA_DIR = Path(os.environ.get("DATA_DIR", PROJECT_ROOT / "data"))
BACKEND_DATA_DIR = Path(os.environ.get("BACKEND_DATA_DIR", BACKEND_DIR / "data"))
PROCESSED_DIR = BACKEND_DATA_DIR / "processed"
OUTPUT_DIR = BACKEND_DATA_DIR / "outputs"
LOG_DIR = BACKEND_DATA_DIR / "logs"
MODELS_DIR = Path(os.environ.get("MODELS_DIR", BACKEND_DIR / "models"))

# Ensure writable directories exist
for folder in [BACKEND_DATA_DIR, PROCESSED_DIR, OUTPUT_DIR, LOG_DIR, MODELS_DIR]:
    folder.mkdir(parents=True, exist_ok=True)

# Master & Raw Input Files
MASTER_DATA_DIR = DATA_DIR / "Master Data"
FOCUS_ITEM_CODES_PATH = MASTER_DATA_DIR / "FocusItemCodes.xlsx"
BUDGET_XLSX_PATH = MASTER_DATA_DIR / "Budget.xlsx"
AGENCY_MAP_XLSX_PATH = MASTER_DATA_DIR / "Agency map.xlsx"

FACT_MONTHLY_CLOSED_CSV = DATA_DIR / "fact_monthly_closed.csv"
FACT_MONTHLY_CLOSED_XLSX = DATA_DIR / "fact_monthly_closed.xlsx"
INVENTORY_XLSX_PATH = DATA_DIR / "Inventory.xlsx"
LICENSE_XLSX_PATH = DATA_DIR / "License.xlsx"
DISTRIBUTOR_PRICE_XLSX_PATH = DATA_DIR / "DistributorPrice.xlsx"
FORECAST_XLSX_PATH = DATA_DIR / "Forecast.xlsx"

# Processed Files
PROCESSED_ACTUAL_CSV = PROCESSED_DIR / "processed_data_actual.csv"
PROCESSED_LIVE_CSV = PROCESSED_DIR / "processed_data_live.csv"
INVENTORY_SNAPSHOT_CSV = PROCESSED_DIR / "inventory_risk_snapshot.csv"

# Model Registry Directories
MODEL_REGISTRY_DIR = MODELS_DIR / "registry"
MODEL_LONG_DIR = MODELS_DIR / "long"
MODEL_MEDIUM_DIR = MODELS_DIR / "medium"
MODEL_SHORT_DIR = MODELS_DIR / "short"

for folder in [MODEL_REGISTRY_DIR, MODEL_LONG_DIR, MODEL_MEDIUM_DIR, MODEL_SHORT_DIR]:
    folder.mkdir(parents=True, exist_ok=True)

# Output Files
FORECAST_LATEST_CSV = OUTPUT_DIR / "forecast_latest.csv"
FORECAST_HORIZON_LATEST_CSV = OUTPUT_DIR / "forecast_horizon_latest.csv"
FORECAST_MASTER_MAPPED_CSV = OUTPUT_DIR / "forecast_master_mapped.csv"
FORECAST_TREND_LATEST_CSV = OUTPUT_DIR / "forecast_trend_latest.csv"
FORECAST_ALL_SKUS_LATEST_CSV = OUTPUT_DIR / "forecast_all_skus_latest.csv"
RISK_LATEST_CSV = OUTPUT_DIR / "risk_latest.csv"
RISK_HORIZON_LATEST_CSV = OUTPUT_DIR / "risk_horizon_latest.csv"
AGENCY_PERFORMANCE_LATEST_CSV = OUTPUT_DIR / "agency_performance_latest.csv"
BUDGET_ANALYSIS_LATEST_CSV = OUTPUT_DIR / "budget_analysis_latest.csv"
TREND_ANALYSIS_LATEST_CSV = OUTPUT_DIR / "trend_analysis_latest.csv"
FORECAST_HORIZON_HISTORY_CSV = OUTPUT_DIR / "forecast_horizon_history.csv"

# String path equivalents for legacy modules that expect str
STR_PROJECT_ROOT = str(PROJECT_ROOT)
STR_DATA_DIR = str(DATA_DIR)
STR_MODELS_DIR = str(MODELS_DIR)
STR_OUTPUT_DIR = str(OUTPUT_DIR)
STR_PROCESSED_DIR = str(PROCESSED_DIR)
STR_LOG_DIR = str(LOG_DIR)
STR_INVENTORY_XLSX_PATH = str(INVENTORY_XLSX_PATH)
STR_DISTRIBUTOR_PRICE_XLSX_PATH = str(DISTRIBUTOR_PRICE_XLSX_PATH)
STR_FORECAST_XLSX_PATH = str(FORECAST_XLSX_PATH)
STR_BUDGET_XLSX_PATH = str(BUDGET_XLSX_PATH)
STR_AGENCY_MAP_XLSX_PATH = str(AGENCY_MAP_XLSX_PATH)
STR_FOCUS_ITEM_CODES_PATH = str(FOCUS_ITEM_CODES_PATH)
STR_FACT_MONTHLY_CLOSED_CSV = str(FACT_MONTHLY_CLOSED_CSV)
STR_FACT_MONTHLY_CLOSED_XLSX = str(FACT_MONTHLY_CLOSED_XLSX)
STR_LICENSE_XLSX_PATH = str(LICENSE_XLSX_PATH)

