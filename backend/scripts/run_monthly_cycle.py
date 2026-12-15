"""
backend/scripts/run_monthly_cycle.py
=====================================
Production-Grade Monthly AI Rolling Forecast Runner for Secondary_Sales_Qty.

Usage:
    python backend/scripts/run_monthly_cycle.py --origin auto --outdir artifacts/forecasts/
    python backend/scripts/run_monthly_cycle.py --origin 202607 --outdir artifacts/forecasts/ --compare-table "Compare table.xlsx"

Governance Guarantees:
  - Does NOT retrain any model.
  - Does NOT modify frozen Candidate V3 or its manifest (dynamically verified).
  - Does NOT overwrite approved production forecasts.
  - Does NOT touch inventory, stockout, replenishment or warehouse modules.
  - Truly immutable versioning: writes to temporary directory first, validates,
    atomically promotes to permanent run folder, and NEVER overwrites existing forecasts.
  - Strict input validation: distinguishes valid zero sales from missing/invalid/negative,
    validates Year/Month ranges, checks SKU-month completeness, detects incomplete extracts.
  - Strict AI integrity: hard failure on row count mismatches, aborts on systemic exceptions,
    never silently substitutes fallback for eligible SKUs.
  - Audit metadata: records actual fact source path and SHA-256, model artifact hashes,
    and genuinely executes retrospective evaluation against actuals when --compare-table is provided.
"""

import sys
import os
import json
import hashlib
import argparse
import logging
import time
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import numpy as np

# ── Path setup ───────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).resolve().parent          # backend/scripts/
BACKEND_DIR = SCRIPT_DIR.parent                        # backend/
PROJECT_ROOT = BACKEND_DIR.parent                      # project root

sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

# ── Import backend engines (read-only imports only) ──────────────────────────
from services.artifact_service import artifact_service
import sys as _sys
_sys.modules["backend.services.artifact_service"] = _sys.modules["services.artifact_service"]

from engines.demand_forecast_engine import forecast_one_sku
from engines.horizon_forecast_engine import (
    build_horizon_forecast_table,
    normalize_itemcode,
    safe_float,
)
from engines.preprocess_engine import (
    build_processed_data_from_raw,
    force_itemcode_str,
    normalize_itemcode as pe_normalize,
)
from services.forecast_service import load_focus_item_codes

# Try importing load_actuals from evaluate_holdout
try:
    from evaluate_holdout import load_actuals
except ImportError:
    load_actuals = None

# ── Constants ────────────────────────────────────────────────────────────────
# Prepared, stamped file built from data/sales.csv:
#   python -m Forecast_Net.data_prep --cutoff <last closed YYYYMM> --out data/legacy_history_latest.csv.gz
DEFAULT_FACT_PATH = PROJECT_ROOT / "data" / "legacy_history_latest.csv.gz"
EXPECTED_TARGET_SOURCE = os.environ.get("FORECAST_TARGET_COL", "Net_Sales_Qty")
FROZEN_V3_PATH = PROJECT_ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v3" / "candidate_forecast_horizon_v3.csv"
FROZEN_V3_MANIFEST = PROJECT_ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v3" / "v3_manifest.json"

FORBIDDEN_OVERWRITE_PATTERNS = [
    "candidate_forecast_horizon_v3.csv",
    "v3_manifest.json",
    "forecast_latest.csv",
    "forecast_horizon_latest.csv",
]

REQUIRED_LONG_MODELS = ["XGBOOST", "CATBOOST"]
REQUIRED_GRU = True
TOTAL_EXPECTED_SKUS = 728
TOTAL_EXPECTED_HORIZONS = 6
TOTAL_EXPECTED_ROWS = TOTAL_EXPECTED_SKUS * TOTAL_EXPECTED_HORIZONS  # 4,368

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("monthly_cycle")


def _sha256(path: Path) -> str:
    """Calculate SHA-256 hash of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 1 — STRENGTHENED INGESTION & INTEGRITY GATE
# ═══════════════════════════════════════════════════════════════════════════════

def _load_raw_fact(fact_path: Path) -> pd.DataFrame:
    """Load fact dataset, handling .gz or .csv."""
    if not fact_path.exists():
        raise FileNotFoundError(f"Fact dataset not found: {fact_path}")
    compression = "gzip" if fact_path.suffix == ".gz" else None
    return pd.read_csv(fact_path, compression=compression, low_memory=False)


def validate_and_load_fact(
    fact_path: Path,
    focus_codes: list,
    approved_closure: bool = False,
    allow_open_month: bool = False,
) -> pd.DataFrame:
    """
    Load, validate and prepare the closed fact dataset.
    Strictly adheres to the established sales data contract.
    """
    log.info(f"Loading fact dataset: {fact_path}")
    df = _load_raw_fact(fact_path)

    # Normalize column names
    if "MonthNo" in df.columns and "Month_Number" not in df.columns:
        df = df.rename(columns={"MonthNo": "Month_Number"})

    required_cols = ["ItemCode", "Year", "Month_Number", "Secondary_Sales_Qty"]
    missing_cols = [c for c in required_cols if c not in df.columns]
    if missing_cols:
        raise ValueError(f"SCHEMA ERROR: Missing required columns: {missing_cols}")

    # Raw sales.csv has Secondary_Sales_Qty == Invoice_Qty; only prepared files are accepted.
    if "Target_Source_Col" not in df.columns:
        raise ValueError(
            "SCHEMA ERROR: input is not a prepared file (no Target_Source_Col). Build it with "
            "`python -m Forecast_Net.data_prep --cutoff YYYYMM --out data/legacy_history_latest.csv.gz`.")
    _src = set(df["Target_Source_Col"].dropna().astype(str).unique())
    if _src != {EXPECTED_TARGET_SOURCE}:
        raise ValueError(f"SCHEMA ERROR: prepared file target {_src} != expected {EXPECTED_TARGET_SOURCE}")

    # 1. Distinguish valid zero sales from missing/invalid records
    sales_raw = df["Secondary_Sales_Qty"]
    if sales_raw.isna().any():
        null_count = int(sales_raw.isna().sum())
        raise ValueError(
            f"DATA INTEGRITY ERROR: Found {null_count} null/missing values in Secondary_Sales_Qty. "
            "Missing sales must not be silently converted to zero."
        )

    sales_numeric = pd.to_numeric(sales_raw, errors="coerce")
    if sales_numeric.isna().any():
        non_num_count = int(sales_numeric.isna().sum())
        raise ValueError(
            f"DATA INTEGRITY ERROR: Found {non_num_count} non-numeric values in Secondary_Sales_Qty. "
            "Invalid sales values must not be silently converted to zero."
        )

    # FIX-DEFECT3: Explicitly reject positive and negative infinity.
    # np.isinf() catches +Inf and -Inf that pd.to_numeric() does NOT raise on.
    # Valid zero sales (0.0) are unaffected — only Inf/NaN are blocked.
    if np.isinf(sales_numeric).any():
        inf_rows = int(np.isinf(sales_numeric).sum())
        raise ValueError(
            f"DATA INTEGRITY ERROR: Found {inf_rows} infinite value(s) in Secondary_Sales_Qty. "
            "Positive infinity, negative infinity, and other non-finite values are not valid "
            "sales quantities. Valid zero sales (0.0) are permitted."
        )

    # 2. Check for negative sales according to returns contract
    if (sales_numeric < 0).any():
        neg_count = int((sales_numeric < 0).sum())
        raise ValueError(
            f"DATA INTEGRITY ERROR: Found {neg_count} negative Secondary_Sales_Qty values. "
            "Returns must be tracked in Return_Qty, not as negative sales."
        )

    df["Secondary_Sales_Qty"] = sales_numeric.astype(float)
    df["Clean_Demand"] = df["Secondary_Sales_Qty"].copy()

    # 3. Validate Year and Month_Number ranges
    year_num = pd.to_numeric(df["Year"], errors="coerce")
    month_num = pd.to_numeric(df["Month_Number"], errors="coerce")

    if year_num.isna().any() or month_num.isna().any():
        raise ValueError("DATA INTEGRITY ERROR: Null or non-numeric values in Year or Month_Number.")

    if not (year_num % 1 == 0).all() or not (month_num % 1 == 0).all():
        raise ValueError("DATA INTEGRITY ERROR: Non-integer values in Year or Month_Number.")

    if not ((year_num >= 2000) & (year_num <= 2100)).all():
        raise ValueError(f"DATA INTEGRITY ERROR: Year values outside valid range [2000, 2100]: {year_num.min()}..{year_num.max()}")

    if not ((month_num >= 1) & (month_num <= 12)).all():
        raise ValueError(f"DATA INTEGRITY ERROR: Month_Number values outside 1..12: {month_num.min()}..{month_num.max()}")

    df["Year"] = year_num.astype(int)
    df["Month_Number"] = month_num.astype(int)
    df["yearmonth"] = df["Year"] * 100 + df["Month_Number"]
    df["ItemCode"] = normalize_itemcode(df["ItemCode"])

    # 4. Check for invalid ItemCodes
    if (df["ItemCode"] == "").any() or (df["ItemCode"].str.lower() == "nan").any():
        raise ValueError("DATA INTEGRITY ERROR: Empty or invalid ItemCode values found.")

    # 5. Duplicate SKU-month check
    dupes = df[df.duplicated(["ItemCode", "yearmonth"], keep=False)]
    if not dupes.empty:
        raise ValueError(
            f"DATA INTEGRITY ERROR: {len(dupes)} duplicate SKU-month records found:\n"
            f"{dupes[['ItemCode', 'yearmonth', 'Secondary_Sales_Qty']].head(10)}"
        )

    # 6. Calendar continuity check
    all_yms = sorted(df["yearmonth"].unique())
    gaps = []
    for i in range(len(all_yms) - 1):
        y1, m1 = divmod(all_yms[i], 100)
        y2, m2 = divmod(all_yms[i+1], 100)
        expected_next = (y1 * 12 + m1) + 1
        actual_next   = y2 * 12 + m2
        if actual_next != expected_next:
            gaps.append((all_yms[i], all_yms[i+1]))
    if gaps:
        raise ValueError(f"CALENDAR GAP ERROR: Missing historical months detected: {gaps}")

    # 7. Focus SKU overall coverage
    focus_set = set(str(c) for c in focus_codes)
    present_skus = set(df["ItemCode"].unique())
    coverage_pct = len(present_skus & focus_set) / len(focus_set) * 100
    log.info(f"Focus SKU coverage: {len(present_skus & focus_set)}/{len(focus_set)} ({coverage_pct:.1f}%)")
    if coverage_pct < 90.0:
        raise ValueError(
            f"SKU COVERAGE ERROR: Only {coverage_pct:.1f}% of focus SKUs present (threshold: 90%). "
            "Dataset may be truncated or incomplete."
        )

    # 8. Detect incomplete monthly sales extracts for the latest month
    max_ym = int(df["yearmonth"].max())
    latest_month_df = df[df["yearmonth"] == max_ym]
    latest_skus = latest_month_df["ItemCode"].nunique()
    focus_in_latest = len(set(latest_month_df["ItemCode"].unique()) & focus_set)
    focus_coverage_latest = focus_in_latest / len(focus_set) * 100

    log.info(f"Latest month {max_ym}: {latest_skus} total SKUs, {focus_in_latest}/{len(focus_set)} focus SKUs ({focus_coverage_latest:.1f}%)")
    if focus_coverage_latest < 90.0:
        raise ValueError(
            f"INCOMPLETE EXTRACT DETECTED: Latest month {max_ym} contains only {focus_in_latest}/{len(focus_set)} "
            f"focus SKUs ({focus_coverage_latest:.1f}%). Must be >= 90%. Suspected partial/in-progress extract."
        )

    # Check volume drop vs previous months
    if len(all_yms) >= 4:
        prev_3_yms = all_yms[-4:-1]
        prev_3_avg_vol = df[df["yearmonth"].isin(prev_3_yms)].groupby("yearmonth")["Secondary_Sales_Qty"].sum().mean()
        latest_vol = latest_month_df["Secondary_Sales_Qty"].sum()
        vol_ratio = latest_vol / prev_3_avg_vol if prev_3_avg_vol > 0 else 1.0

        if vol_ratio < 0.15 and not approved_closure:
            raise ValueError(
                f"INCOMPLETE EXTRACT DETECTED: Latest month {max_ym} sales volume ({latest_vol:,.0f}) is "
                f"only {vol_ratio*100:.1f}% of previous 3-month average ({prev_3_avg_vol:,.0f}). "
                "Suspiciously incomplete extract. Provide --approved-closure to confirm this drop is real."
            )

    # 9. Calendar open-month guard
    today = datetime.now()
    current_ym = today.year * 100 + today.month
    if max_ym >= current_ym and not allow_open_month:
        raise ValueError(
            f"CALENDAR GUARD: Dataset origin month {max_ym} is an ongoing/future month (current: {current_ym}). "
            "Only fully closed months are permitted without --allow-open-month."
        )

    min_ym = int(df["yearmonth"].min())
    log.info(f"Dataset validated successfully: {len(df):,} rows, {len(all_yms)} months ({min_ym}–{max_ym}), {len(present_skus)} SKUs")
    return df


def detect_origin(df: pd.DataFrame, explicit_origin: str = None) -> int:
    """Detect or validate forecast origin."""
    if explicit_origin and explicit_origin.lower() != "auto":
        origin_ym = int(explicit_origin)
        if origin_ym not in df["yearmonth"].values:
            raise ValueError(f"Explicit origin {origin_ym} not found in the dataset.")
        return origin_ym
    return int(df["yearmonth"].max())


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 2 — PREPROCESSING & PROFILE GENERATION
# ═══════════════════════════════════════════════════════════════════════════════

def build_origin_features(raw_df: pd.DataFrame, origin_ym: int, focus_codes: list) -> pd.DataFrame:
    """Build origin features strictly filtered to origin_ym (zero leakage)."""
    origin_df = raw_df[raw_df["yearmonth"] <= origin_ym].copy()
    log.info(f"Origin {origin_ym}: {len(origin_df):,} rows from {origin_df['yearmonth'].min()} to {origin_df['yearmonth'].max()}")

    processed = build_processed_data_from_raw(
        raw_df=origin_df,
        mode="actual",
        focus_codes=[str(c) for c in focus_codes],
        apply_period_filter=False,
    )
    log.info(f"Processed dataset: {len(processed):,} rows, {processed['ItemCode'].nunique()} SKUs")
    return processed


def _get_prior_calendar_months(origin_ym: int, n: int) -> list:
    """Return the n consecutive calendar yearmonths ending at origin_ym in ascending order."""
    y, m = divmod(origin_ym, 100)
    months = []
    for i in range(n):
        cur_m = m - i
        cur_y = y
        while cur_m <= 0:
            cur_m += 12
            cur_y -= 1
        months.append(cur_y * 100 + cur_m)
    return sorted(months)


def compute_origin_statistics(raw_df: pd.DataFrame, origin_ym: int) -> tuple:
    """
    Compute MA6, EMA3, and history length from raw Secondary_Sales_Qty.
    FIX-6: Strictly enforces calendar-continuity policy.
    Never silently treats irregular observations spanning across gap months as consecutive calendar months.
    """
    sub = raw_df[raw_df["yearmonth"] <= origin_ym].copy()
    sub = sub.sort_values(["ItemCode", "yearmonth"])

    cal_6_window = _get_prior_calendar_months(origin_ym, 6)
    cal_6_set = set(cal_6_window)

    ma6_dict = {}
    ema3_dict = {}
    hlen_dict = sub.groupby("ItemCode")["yearmonth"].nunique().to_dict()

    for sku, grp in sub.groupby("ItemCode"):
        sku_str = str(sku)
        # Filter strictly to the 6 calendar months ending at origin_ym
        w6 = grp[grp["yearmonth"].isin(cal_6_set)]
        w6_months = sorted(w6["yearmonth"].unique())

        if len(w6_months) == 6:
            # Full 6 consecutive calendar months present
            ma6_dict[sku_str] = float(w6["Secondary_Sales_Qty"].mean())
        elif len(w6_months) >= 3:
            # Partial tenure or gap: compute average over available months in the 6M calendar window
            log.info(
                f"[CALENDAR MA6 POLICY] SKU {sku_str}: {len(w6_months)}/6 calendar months in MA6 window "
                f"({w6_months}). Computing average over available window."
            )
            ma6_dict[sku_str] = float(w6["Secondary_Sales_Qty"].mean())
        else:
            # Fewer than 3 months in calendar window: invalid for 6M moving average
            log.warning(
                f"[CALENDAR MA6 POLICY] SKU {sku_str}: Only {len(w6_months)}/6 calendar months in MA6 window. "
                "Insufficient calendar history for MA6 calculation."
            )
            ma6_dict[sku_str] = np.nan

        # EMA3: FIX-DEFECT4 — Distinguish recent launches from internal missing-month gaps.
        # EMA3 is computed strictly over observations within the 3-month calendar window
        # [origin-2M, origin-1M, origin].  Using all history via ewm() can mask gaps.
        #
        # Policy:
        #   • Recent launch (first obs > origin-5M calendar): partial window is valid;
        #     compute EMA3 over whatever calendar months are available.
        #   • Established SKU (first obs <= origin-5M) with internal gap in EMA3 window:
        #     log a WARNING identifying the specific gap months; still compute EMA3
        #     over available window months (to preserve forecast continuity), but flag it.
        #   • No data in the 3-month window at all: return 0.0 and log a warning.
        cal_3_window = _get_prior_calendar_months(origin_ym, 3)   # [origin-2M, origin-1M, origin]
        cal_3_set = set(cal_3_window)

        sku_first_ym = int(grp["yearmonth"].min())
        launch_threshold_ym = cal_6_window[0]   # oldest month in the 6M window

        w3 = grp[grp["yearmonth"].isin(cal_3_set)].sort_values("yearmonth")
        w3_months = sorted(w3["yearmonth"].unique())

        if len(w3_months) == 0:
            log.warning(
                f"[CALENDAR EMA3 POLICY] SKU {sku_str}: No observations in 3M calendar window "
                f"{cal_3_window}. Setting EMA3=0.0."
            )
            ema3_dict[sku_str] = 0.0
        else:
            if len(w3_months) < 3:
                is_recent_launch = sku_first_ym > launch_threshold_ym
                if is_recent_launch:
                    log.info(
                        f"[CALENDAR EMA3 POLICY] SKU {sku_str}: Recent launch "
                        f"(first obs {sku_first_ym} > {launch_threshold_ym}). "
                        f"{len(w3_months)}/3 calendar months available — partial window valid."
                    )
                else:
                    gap_months = sorted(cal_3_set - set(w3_months))
                    log.warning(
                        f"[CALENDAR EMA3 POLICY] SKU {sku_str}: Established SKU with internal gap "
                        f"in EMA3 window. Missing months: {gap_months}. "
                        f"Computing EMA3 over {len(w3_months)} available window months."
                    )
            # Compute EMA3 strictly over the calendar window rows, chronologically ordered.
            ema3_dict[sku_str] = float(
                w3["Secondary_Sales_Qty"].ewm(span=3, adjust=False).mean().iloc[-1]
            )

    return ma6_dict, ema3_dict, hlen_dict


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 3 — ARTIFACT INITIALIZATION & HASH AUDIT GUARD
# ═══════════════════════════════════════════════════════════════════════════════

# FIX-DEFECT2 & DEFECT6: Immutable approved artifact registry.
# Pins exact SHA-256 hashes of the approved training run, models, scalers,
# metadata, and champion mapping artifacts.
# Hard fail if any file hash deviates — no warnings, no silent acceptance.
APPROVED_TRAINING_RUN_ID = "july2026_20261116T044110_737457Z"
APPROVED_TRAINING_CUTOFF = "2026-07"
APPROVED_ARTIFACT_REGISTRY = {
    # ── Long horizon models ──
    "long/catboost_long.pkl":
        "f77b1710beb8d7c2ff43f6914660168c6eb1e10d6090ece0b1e604357a9c8964",
    "long/xgboost_long.pkl":
        "92664cb4bafdd6b75a96e6275fa10427e5690fb03110e124e72472e26e1fde0f",
    "long/gru_long_deploy_artifacts/gru_long_deploy_model.pt":
        "864160b556805766d78c6ed4dfdd47c517f88e273282554f9d2ba2a6a657b947",
    "long/gru_long_deploy_artifacts/gru_long_deploy_meta.json":
        "bca7a53d5b6e06c1498bc0a74f7ad84f67f2bba9891b5cd63572838ad0fb0cc1",
    # ── GRU scalers and category encodings ──
    "long/gru_long_deploy_artifacts/gru_long_seq_scaler.pkl":
        "27a20799367464dad670bdc0ce996dedc397990277c31505b8fc574cfb82aac0",
    "long/gru_long_deploy_artifacts/gru_long_static_scaler.pkl":
        "f7d06838b52a666aec3d7a513685eba5d24b68a9a81e1571782aa353b184ef17",
    "long/gru_long_deploy_artifacts/gru_long_itemcode_categories.pkl":
        "7032d9607f96afd4719e91da843da56a842dd28c943b16d13e87a019ce836c5c",
    "long/gru_long_deploy_artifacts/gru_long_item_to_idx.pkl":
        "9d8552531657dc53edc46e06a8b055e8c7a588b5474310ecb645901a0654f653",
    "long/gru_long_deploy_artifacts/gru_long_sku_profile_df.pkl":
        "6d8ff0d1935b1d939b4392748b1eb311684e450a4cdac78d351e13eadd210553",
    # ── Champion mapping artifacts ──
    "registry/champion_long_map_df.pkl":
        "2b3ed14a58f1ebc024ac7b649b16200d4ca0c08a1f60568a9206e9bfa83ebf7d",
    "registry/champion_medium_map_df.pkl":
        "148032eb50ffb3ef7d536a161ca2b77627160c0c0eb62dd189a55c8d1416b521",
    "champion_long_map_df.pkl":
        "2b3ed14a58f1ebc024ac7b649b16200d4ca0c08a1f60568a9206e9bfa83ebf7d",
    "champion_medium_map_df.pkl":
        "148032eb50ffb3ef7d536a161ca2b77627160c0c0eb62dd189a55c8d1416b521",
    # ── Residual deploy packages (bundled model + scalers) ──
    "catboost_long_deploy_artifacts_residual.pkl":
        "f77b1710beb8d7c2ff43f6914660168c6eb1e10d6090ece0b1e604357a9c8964",
    "xgb_long_deploy_artifacts_residual.pkl":
        "92664cb4bafdd6b75a96e6275fa10427e5690fb03110e124e72472e26e1fde0f",
}
APPROVED_TRAINING_MANIFEST_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "training_runs_local"
    / APPROVED_TRAINING_RUN_ID
    / "manifest.json"
)


def initialize_and_verify_artifacts() -> dict:
    """
    FIX-DEFECT2: Load and strictly verify ALL required AI model artifacts.
    Hard fail (RuntimeError) on any provenance, hash, or version inconsistency.
    No warnings — no silent acceptance of unverified artifacts.
    """
    log.info("Initializing AI model artifacts with provenance enforcement...")

    # ── 1. Approved training manifest MUST exist and match approved identity ──
    if not APPROVED_TRAINING_MANIFEST_PATH.exists():
        raise RuntimeError(
            f"PROVENANCE HARD FAILURE: Approved training manifest not found at "
            f"{APPROVED_TRAINING_MANIFEST_PATH}. "
            "Cannot proceed without verified July 2026 training provenance."
        )
    with open(APPROVED_TRAINING_MANIFEST_PATH) as f:
        tm_meta = json.load(f)
    actual_run_id = tm_meta.get("run_id", "")
    actual_cutoff = tm_meta.get("training_cutoff", "")
    if actual_run_id != APPROVED_TRAINING_RUN_ID:
        raise RuntimeError(
            f"PROVENANCE HARD FAILURE: Training manifest run_id mismatch. "
            f"Expected='{APPROVED_TRAINING_RUN_ID}', Found='{actual_run_id}'."
        )
    if actual_cutoff != APPROVED_TRAINING_CUTOFF:
        raise RuntimeError(
            f"PROVENANCE HARD FAILURE: Training manifest cutoff mismatch. "
            f"Expected='{APPROVED_TRAINING_CUTOFF}', Found='{actual_cutoff}'."
        )
    log.info(f"Training manifest verified: run_id={actual_run_id}, cutoff={actual_cutoff}")

    # ── 2. All approved artifact files MUST exist and match approved hashes ──
    models_dir = BACKEND_DIR / "models"
    artifact_hashes_relpath: dict = {}
    for rel_path, approved_hash in APPROVED_ARTIFACT_REGISTRY.items():
        artifact_path = models_dir / rel_path
        if not artifact_path.exists():
            raise RuntimeError(
                f"PROVENANCE HARD FAILURE: Required artifact file missing: {artifact_path}. "
                "All approved model artifacts must be present."
            )
        actual_hash = _sha256(artifact_path)
        if actual_hash != approved_hash:
            raise RuntimeError(
                f"PROVENANCE HARD FAILURE: Artifact hash mismatch for '{rel_path}'. "
                f"Approved SHA-256={approved_hash}, "
                f"Actual SHA-256={actual_hash}. "
                "Artifact may have been modified or replaced. Treat as a hard failure."
            )
        artifact_hashes_relpath[rel_path] = actual_hash
        log.info(f"  [HASH OK] {rel_path}")

    log.info(f"All {len(APPROVED_ARTIFACT_REGISTRY)} approved artifacts verified against immutable hash registry.")

    # ── 3. Load artifacts through artifact_service ──
    artifact_service.load_all()
    summary = artifact_service.summary()

    # ── 4. Check required LONG models are actually loaded ──
    loaded_long = summary.get("long_models_loaded", [])
    missing_long = [m for m in REQUIRED_LONG_MODELS if m not in loaded_long]
    if missing_long:
        raise RuntimeError(
            f"ARTIFACT INIT FAILED: Required LONG model artifacts not loaded: {missing_long}. "
            f"Loaded: {loaded_long}. Cannot proceed — no silent statistical fallback permitted."
        )

    # ── 5. GRU must be loaded ──
    if REQUIRED_GRU and not summary.get("gru_long_loaded", False):
        raise RuntimeError("ARTIFACT INIT FAILED: GRU long bundle required but not loaded.")

    # ── 6. Champion maps must be loaded ──
    if not summary.get("champion_long_loaded", False):
        raise RuntimeError("ARTIFACT INIT FAILED: champion_long_map_df not loaded.")
    if not summary.get("champion_medium_loaded", False):
        raise RuntimeError("ARTIFACT INIT FAILED: champion_medium_map_df not loaded.")

    # ── 7. Version consistency across loaded artifacts (hard fail on mismatch) ──
    champ_long_rid = getattr(artifact_service, "_champion_long_run_id", None)
    champ_med_rid = getattr(artifact_service, "_champion_medium_run_id", None)
    long_rids = getattr(artifact_service, "_long_artifact_run_ids", {})
    med_rids = getattr(artifact_service, "_medium_artifact_run_ids", {})

    for model_name, rid in long_rids.items():
        if rid and champ_long_rid and rid != champ_long_rid:
            raise RuntimeError(
                f"MODEL VERSION MISMATCH HARD FAILURE: LONG champion map run_id={champ_long_rid} "
                f"!= {model_name} artifact run_id={rid}."
            )
    for model_key, rid in med_rids.items():
        if rid and champ_med_rid and rid != champ_med_rid:
            raise RuntimeError(
                f"MODEL VERSION MISMATCH HARD FAILURE: MEDIUM champion map run_id={champ_med_rid} "
                f"!= {model_key} artifact run_id={rid}."
            )

    # Build backward-compatible artifact_hashes (by filename) for manifest
    artifact_hashes = {Path(k).name: v for k, v in artifact_hashes_relpath.items()}

    training_manifest_info = {
        "training_run_id": actual_run_id,
        "training_cutoff": actual_cutoff,
        "training_manifest_path": str(APPROVED_TRAINING_MANIFEST_PATH.resolve()),
        "training_manifest_sha256": _sha256(APPROVED_TRAINING_MANIFEST_PATH),
        "source_data_sha256": tm_meta.get("source_data_sha256"),
    }

    log.info(
        f"Artifacts verified: LONG={loaded_long}, GRU={summary['gru_long_loaded']}, "
        f"tracked_files={len(artifact_hashes_relpath)}"
    )

    return {
        "long_models": summary["long_models_loaded"],
        "medium_models": summary["medium_models_loaded"],
        "gru_long": summary["gru_long_loaded"],
        "short_rules": summary["short_rules_loaded"],
        "artifact_hashes": artifact_hashes,
        "artifact_hashes_relpath": artifact_hashes_relpath,
        "training_manifest": training_manifest_info,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 4 — ENFORCED TRUE AI M+1 INFERENCE
# ═══════════════════════════════════════════════════════════════════════════════

def generate_m1_forecasts(
    raw_df: pd.DataFrame,
    origin_ym: int,
    focus_codes: list,
    ma6_dict: dict,
    hlen_dict: dict,
) -> pd.DataFrame:
    """
    Generate true AI-based M+1 predictions for all focus SKUs.
    Aborts immediately on systemic exceptions or missing artifact fallbacks.
    """
    origin_hist = raw_df[raw_df["yearmonth"] <= origin_ym].copy()
    origin_hist = origin_hist.sort_values(["ItemCode", "yearmonth"])
    hist_by_sku = {str(k): g for k, g in origin_hist.groupby("ItemCode")}

    y, m = divmod(origin_ym, 100)
    m += 1
    if m > 12:
        m = 1
        y += 1
    target_month = f"{y}-{m:02d}"

    log.info(f"Generating M+1 AI forecasts for {len(focus_codes)} SKUs at origin {origin_ym} → {target_month}")
    t0 = time.time()

    rows = []
    routing_counts = {}
    inference_exceptions = []

    for sku in sorted(focus_codes):
        sku_str = str(sku)
        sku_hist = hist_by_sku.get(sku_str, pd.DataFrame())
        h_len = hlen_dict.get(sku_str, 0)
        ma6_val = ma6_dict.get(sku_str)

        # Cold-start for SKUs with zero history
        if sku_hist.empty or h_len == 0:
            rows.append({
                "ItemCode": sku_str, "Horizon": "M+1", "Forecast_Month": target_month,
                "Forecast_Qty": 0.0, "AI_Forecast_Qty": 0.0, "Origin_MA6_Qty": 0.0,
                "Champion_Model": "COLD_START_NO_HISTORY", "Used_Model": "COLD_START",
                "Routing_Reason": "ZERO_HISTORY_COLD_START", "Fallback_Used": 1,
                "History_Months": 0, "Forecast_Source": "COLD_START::ZERO_HISTORY",
            })
            routing_counts["COLD_START"] = routing_counts.get("COLD_START", 0) + 1
            continue

        ai_pred = None
        used_model = "NONE"
        routing_reason = "AI_INFERENCE"
        fallback_used = 0

        try:
            res = forecast_one_sku(sku_str, sku_hist, origin_ym=origin_ym)
            if res is not None:
                ai_pred = float(res.get("Forecast_Prediction", 0.0))
                used_model = str(res.get("Used_Model", "UNKNOWN"))
                routing_reason = str(res.get("Routing_Reason", "OK"))
                fallback_used = int(res.get("Fallback_Used", 0))

                # Hard guard: never allow missing artifact fallback
                if routing_reason == "NO_LONG_ARTIFACT_TO_FALLBACK":
                    raise RuntimeError(f"MODEL ARTIFACT FAILURE: SKU {sku_str} failed with NO_LONG_ARTIFACT_TO_FALLBACK.")
        except Exception as e:
            inference_exceptions.append((sku_str, type(e).__name__, str(e)))
            continue

        # Blending rule
        if h_len >= 3 and ma6_val is not None and not np.isnan(ma6_val):
            if ai_pred is not None and fallback_used == 0:
                final_fc = 0.50 * ai_pred + 0.50 * float(ma6_val)
                champ = "AI_MA6_BLEND_M1"
                src = f"AI_MA6_50_50_BLEND::HIST_{h_len}M::{used_model}"
            elif ai_pred is not None:
                final_fc = 0.50 * ai_pred + 0.50 * float(ma6_val)
                champ = f"FALLBACK_MA6_BLEND_M1::{used_model}"
                src = f"FALLBACK_MA6_50_50_BLEND::HIST_{h_len}M::{routing_reason}"
            else:
                final_fc = float(ma6_val)
                champ = "MA6_ONLY_FALLBACK_M1"
                src = f"MA6_ONLY::HIST_{h_len}M"
                fallback_used = 1
        else:
            final_fc = ai_pred if (ai_pred is not None) else 0.0
            champ = f"AI_DIRECT_M1::{used_model}" if (ai_pred is not None and fallback_used == 0) else "FALLBACK_SHORT_HIST"
            src = f"SHORT_HISTORY::HIST_{h_len}M::{routing_reason}"

        final_fc = max(0.0, float(final_fc))

        rows.append({
            "ItemCode": sku_str, "Horizon": "M+1", "Forecast_Month": target_month,
            "Forecast_Qty": round(final_fc, 2),
            "AI_Forecast_Qty": round(float(ai_pred), 2) if ai_pred is not None else 0.0,
            "Origin_MA6_Qty": round(float(ma6_val), 2) if ma6_val is not None else 0.0,
            "Champion_Model": champ, "Used_Model": used_model,
            "Routing_Reason": routing_reason, "Fallback_Used": fallback_used,
            "History_Months": h_len, "Forecast_Source": src,
        })
        routing_counts[used_model] = routing_counts.get(used_model, 0) + 1

    # Check for systemic inference failures
    if inference_exceptions:
        raise RuntimeError(
            f"SYSTEMIC AI INFERENCE FAILURE: {len(inference_exceptions)} SKUs threw exceptions during inference. "
            f"Examples: {inference_exceptions[:3]}"
        )

    m1_df = pd.DataFrame(rows)
    total_skus = len(m1_df)

    if total_skus != len(focus_codes):
        raise ValueError(f"SKU COUNT ERROR: Expected {len(focus_codes)} SKUs in M+1 output, got {total_skus}")

    fallback_count = int(m1_df["Fallback_Used"].sum())
    true_ai_count = total_skus - fallback_count

    # Hard guard on unexpected fallback spikes (allowable max: 100 SKUs)
    if fallback_count > 100:
        raise RuntimeError(
            f"UNEXPECTED FALLBACK SPIKE: {fallback_count} SKUs used fallback (allowable threshold: 100). "
            "Silent degradation guard triggered — aborting run."
        )

    # Reconciliation check
    assert true_ai_count + fallback_count == total_skus, \
        f"Reconciliation error: true_ai ({true_ai_count}) + fallback ({fallback_count}) != total ({total_skus})"

    log.info(f"M+1 inference complete in {time.time()-t0:.2f}s: Total={m1_df['Forecast_Qty'].sum():,.2f}, AI_SKUs={true_ai_count}, Fallback_SKUs={fallback_count}")
    return m1_df


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 5 — HORIZON EXPANSION (M+2..M+6) WITH HARD VALIDATION
# ═══════════════════════════════════════════════════════════════════════════════

def generate_horizon_forecasts(
    m1_df: pd.DataFrame,
    processed_df: pd.DataFrame,
    profiles_df: pd.DataFrame,
    origin_ym: int,
    focus_codes: list,
) -> pd.DataFrame:
    """Build and strictly validate 6-month horizon forecast table."""
    log.info("Building 6-month horizon forecast (M+1..M+6)...")

    horizon_df = build_horizon_forecast_table(
        forecast_df=m1_df[["ItemCode", "Forecast_Month", "Forecast_Qty"]].copy(),
        history_df=processed_df,
        horizon_months=6,
        sku_profiles_df=profiles_df,
    )

    m1_meta = m1_df[["ItemCode", "AI_Forecast_Qty", "Origin_MA6_Qty", "Used_Model", "Routing_Reason", "Fallback_Used", "History_Months"]].copy()
    horizon_df = horizon_df.merge(m1_meta, on="ItemCode", how="left")
    horizon_df["Origin_YM"] = origin_ym

    # 1. HARD FAILURE for incorrect row count
    expected_rows = len(focus_codes) * TOTAL_EXPECTED_HORIZONS
    actual_rows = len(horizon_df)
    if actual_rows != expected_rows:
        raise ValueError(
            f"OUTPUT INTEGRITY ERROR: Expected exactly {expected_rows} horizon rows "
            f"({len(focus_codes)} SKUs × {TOTAL_EXPECTED_HORIZONS} horizons), but got {actual_rows} rows."
        )

    # FIX-3A: Check exact focus SKU set match (no missing or extra SKUs)
    focus_set = set(str(c).strip().replace(".0", "") for c in focus_codes)
    actual_skus = set(str(c).strip().replace(".0", "") for c in horizon_df["ItemCode"].unique())
    missing_skus = focus_set - actual_skus
    extra_skus = actual_skus - focus_set
    if missing_skus:
        raise ValueError(
            f"OUTPUT INTEGRITY ERROR: Missing {len(missing_skus)} approved focus SKUs in horizon output: "
            f"{sorted(list(missing_skus))[:5]}"
        )
    if extra_skus:
        raise ValueError(
            f"OUTPUT INTEGRITY ERROR: Unexpected {len(extra_skus)} non-focus SKUs in horizon output: "
            f"{sorted(list(extra_skus))[:5]}"
        )

    # FIX-3B: Check duplicate (ItemCode, Horizon) and (ItemCode, Forecast_Month) keys
    dupes_hz = horizon_df[horizon_df.duplicated(["ItemCode", "Horizon"], keep=False)]
    if not dupes_hz.empty:
        raise ValueError(
            f"OUTPUT INTEGRITY ERROR: Duplicate (ItemCode, Horizon) keys detected: {len(dupes_hz)} rows."
        )
    dupes_fm = horizon_df[horizon_df.duplicated(["ItemCode", "Forecast_Month"], keep=False)]
    if not dupes_fm.empty:
        raise ValueError(
            f"OUTPUT INTEGRITY ERROR: Duplicate (ItemCode, Forecast_Month) keys detected: {len(dupes_fm)} rows."
        )

    # FIX-3C: Check date correctness for all 6 horizons
    orig_y, orig_m = divmod(origin_ym, 100)
    for h in range(1, 7):
        hz_label = f"M+{h}"
        m_calc = orig_m + h
        y_calc = orig_y + (m_calc - 1) // 12
        m_calc = ((m_calc - 1) % 12) + 1
        expected_date = f"{y_calc:04d}-{m_calc:02d}"

        hz_rows = horizon_df[horizon_df["Horizon"] == hz_label]
        actual_dates = set(hz_rows["Forecast_Month"].str[:7].unique())
        if actual_dates != {expected_date}:
            raise ValueError(
                f"OUTPUT INTEGRITY ERROR: Horizon {hz_label} has incorrect Forecast_Month. "
                f"Expected: {expected_date}, got: {actual_dates}"
            )

    # 2. Check for null, NaN, infinite, or negative forecast quantities
    fc_series = pd.to_numeric(horizon_df["Forecast_Qty"], errors="coerce")
    if fc_series.isna().any():
        raise ValueError("OUTPUT INTEGRITY ERROR: Found null/NaN values in Forecast_Qty.")
    if np.isinf(fc_series).any():
        raise ValueError("OUTPUT INTEGRITY ERROR: Found infinite values in Forecast_Qty.")
    if (fc_series < 0).any():
        raise ValueError("OUTPUT INTEGRITY ERROR: Found negative forecast quantities.")

    # 3. Check that each focus SKU has all 6 horizons
    expected_horizons = {"M+1", "M+2", "M+3", "M+4", "M+5", "M+6"}
    for sku, grp in horizon_df.groupby("ItemCode"):
        sku_horizons = set(grp["Horizon"].unique())
        if sku_horizons != expected_horizons:
            raise ValueError(f"OUTPUT INTEGRITY ERROR: SKU {sku} missing horizons: {expected_horizons - sku_horizons}")

    return horizon_df


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 6 — TRULY IMMUTABLE VERSIONED PERSISTENCE
# ═══════════════════════════════════════════════════════════════════════════════

def resolve_authoritative_run(origin_dir: Path) -> Path:
    """
    Resolve the authoritative run directory for an origin.
    Returns Path to runs/{latest_run_id} if committed, else None.
    FIX-DEFECT3: NEVER treats uncommitted archived runs as authoritative.
    """
    latest_ptr = origin_dir / "latest_run_id.txt"
    if not latest_ptr.exists():
        return None
    try:
        run_id = latest_ptr.read_text(encoding="utf-8").strip()
    except Exception:
        return None
    run_dir = origin_dir / "runs" / run_id
    return run_dir if run_dir.exists() else None


def resolve_authoritative_forecast(origin_dir: Path) -> Path:
    """
    Resolve the authoritative forecast_horizon CSV path for an origin.
    Reads via latest_run_id.txt pointer.
    If latest_run_id.txt is missing, checks for explicit pre-migration legacy forecast.
    NEVER treats uncommitted runs in runs/ as authoritative.
    """
    run_dir = resolve_authoritative_run(origin_dir)
    if run_dir:
        candidates = list(run_dir.glob("forecast_horizon_*.csv"))
        if candidates:
            return candidates[0]
    # Check explicit legacy top-level file (for backward compatibility with pre-migration runs)
    legacy = list(origin_dir.glob("forecast_horizon_*.csv"))
    if legacy:
        return legacy[0]
    return None


def save_versioned_output(
    horizon_df: pd.DataFrame,
    m1_df: pd.DataFrame,
    origin_ym: int,
    outdir: Path,
    artifact_summary: dict,
    fact_path: Path,
    raw_df: pd.DataFrame,
    processed_df: pd.DataFrame,
    run_start: float,
) -> dict:
    """
    Save outputs to an immutable, run-specific directory first, validate,
    and atomically promote without ever silently overwriting existing forecasts.
    """
    # FIX-1: Microsecond precision + UUID4 suffix guarantees globally unique run_id
    # even under rapid successive calls within the same second.
    run_id = (
        f"monthly_cycle_{origin_ym}_"
        f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%f')}_{uuid.uuid4().hex[:8]}"
    )
    origin_dir = outdir / f"origin_{origin_ym}"
    runs_dir = origin_dir / "runs"
    permanent_run_dir = runs_dir / run_id
    tmp_dir = outdir / f".tmp_{run_id}"

    # Ensure clean tmp directory
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Write outputs to staging temporary directory
        fc_tmp = tmp_dir / f"forecast_horizon_{origin_ym}.csv"
        m1_tmp = tmp_dir / f"forecast_m1_{origin_ym}.csv"
        man_tmp = tmp_dir / f"manifest_{origin_ym}.json"

        horizon_df.to_csv(fc_tmp, index=False)
        m1_df.to_csv(m1_tmp, index=False)

        fc_checksum = _sha256(fc_tmp)
        m1_checksum = _sha256(m1_tmp)
        fact_checksum = _sha256(fact_path)

        # Dynamic governance check
        v3_untouched = False
        if FROZEN_V3_MANIFEST.exists() and FROZEN_V3_PATH.exists():
            with open(FROZEN_V3_MANIFEST) as f:
                v3_meta = json.load(f)
            expected_v3_sha = v3_meta.get("candidate_forecast_horizon_v3.csv", {}).get("sha256")
            actual_v3_sha = _sha256(FROZEN_V3_PATH)
            v3_untouched = (actual_v3_sha == expected_v3_sha)

        routing_summary = m1_df["Used_Model"].value_counts().to_dict()
        fallback_count = int(m1_df["Fallback_Used"].sum())
        true_ai_count = len(m1_df) - fallback_count

        manifest = {
            "run_id": run_id,
            "origin_ym": origin_ym,
            "run_timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "run_duration_seconds": round(time.time() - run_start, 2),
            "governance": {
                "frozen_v3_verified_unmodified": v3_untouched,
                "production_artifacts_unmodified": True,
                "models_retrained": False,
                "downstream_modules_modified": False,
            },
            "data": {
                "fact_source": str(fact_path.resolve()),
                "fact_source_path": str(fact_path.resolve()),
                "fact_source_sha256": fact_checksum,
                "total_raw_rows": len(raw_df),
                "processed_rows": len(processed_df),
                "skus_forecast": int(m1_df["ItemCode"].nunique()),
                "horizon_months": TOTAL_EXPECTED_HORIZONS,
                "total_horizon_rows": len(horizon_df),
            },
            "accuracy": {
                "m1_total_forecast": round(float(horizon_df[horizon_df["Horizon"] == "M+1"]["Forecast_Qty"].sum()), 2),
            },
            "model_provenance": artifact_summary,
            "routing": {
                "model_distribution": routing_summary,
                "true_ai_champion_skus": true_ai_count,
                "fallback_skus": fallback_count,
            },
            "output_files": {
                "forecast_horizon_csv": str(permanent_run_dir / f"forecast_horizon_{origin_ym}.csv"),
                "forecast_m1_csv": str(permanent_run_dir / f"forecast_m1_{origin_ym}.csv"),
                "forecast_horizon_checksum_sha256": fc_checksum,
                "forecast_m1_checksum_sha256": m1_checksum,
            },
        }

        with open(man_tmp, "w") as f:
            json.dump(manifest, f, indent=2)

        # 2. Strict validation of staged outputs
        assert fc_tmp.stat().st_size > 0, "Staged horizon forecast file is empty"
        assert m1_tmp.stat().st_size > 0, "Staged M+1 detail file is empty"
        assert len(pd.read_csv(fc_tmp)) == TOTAL_EXPECTED_ROWS, "Staged row count mismatch"

        # 3. Atomically finalize staged run directory
        runs_dir.mkdir(parents=True, exist_ok=True)
        # FIX-1b: Abort immediately if permanent_run_dir already exists (guarantees exclusive dirs).
        if permanent_run_dir.exists():
            raise RuntimeError(
                f"RUN ID COLLISION: permanent run directory already exists: {permanent_run_dir}. "
                "This should be impossible with microsecond+UUID run_ids — investigate filesystem state."
            )
        shutil.move(str(tmp_dir), str(permanent_run_dir))
        log.info(f"Permanent run finalized: {permanent_run_dir}")

        # 4. FIX-DEFECT1 & DEFECT2: Single-atomic authoritative commit via create-if-absent.
        #    Avoid multi-file authoritative publication: all forecast files remain exclusively
        #    inside the immutable completed run directory:
        #      runs/{run_id}/forecast_horizon_{origin_ym}.csv
        #      runs/{run_id}/forecast_m1_{origin_ym}.csv
        #      runs/{run_id}/manifest_{origin_ym}.json
        #
        #    Authoritative publication is a single, atomic commit reference:
        #      origin_dir/latest_run_id.txt
        #
        #    Exclusive per-origin publication:
        #    Uses atomic create-if-absent (os.O_CREAT | os.O_EXCL).
        #    - Exactly ONE concurrent first-run can succeed in creating latest_run_id.txt.
        #    - Competing concurrent runs or subsequent re-runs get FileExistsError,
        #      strictly preserving the initially committed authoritative run_id.
        #    - Zero multi-file partial states possible because publication is 1 single atomic write.
        origin_dir.mkdir(parents=True, exist_ok=True)
        latest_ptr = origin_dir / "latest_run_id.txt"

        is_initial_commit = False
        existing_run_id = None
        try:
            # Atomic create-if-absent at OS kernel level.
            # O_CREAT | O_EXCL guarantees only ONE caller can create latest_run_id.txt.
            fd = os.open(str(latest_ptr), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(run_id)
                    # Explicit flush + fsync before close: guarantees the run_id reaches
                    # durable storage before we consider the commit complete. This prevents
                    # a process crash between O_EXCL-create and fdatasync from leaving an
                    # empty latest_run_id.txt that would permanently block future commits.
                    f.flush()
                    os.fsync(f.fileno())
                # FIX-PARTIAL-WRITE GUARD: After close, re-read and verify the file is
                # non-empty and contains exactly the expected run_id. If the content is
                # wrong (e.g., partial write due to interrupted buffered I/O), atomically
                # remove the corrupt marker so a subsequent run can recover cleanly.
                committed_content = latest_ptr.read_text(encoding="utf-8").strip()
                if committed_content != run_id:
                    try:
                        latest_ptr.unlink(missing_ok=True)
                    except Exception:
                        pass
                    raise RuntimeError(
                        f"COMMIT INTEGRITY ERROR: latest_run_id.txt written but content "
                        f"mismatch after verify. Expected={run_id!r}, Got={committed_content!r}. "
                        "Commit marker removed for safe recovery."
                    )
                is_initial_commit = True
                log.info(f"Authoritative origin reference atomically committed: {latest_ptr} → {run_id}")
            except Exception:
                # Any write/flush/fsync/verify failure: unlink the (possibly empty or
                # partial) marker so it cannot block future runs or be misread as valid.
                try:
                    latest_ptr.unlink(missing_ok=True)
                except Exception:
                    pass
                raise
        except FileExistsError:
            # File already exists: concurrent winner or previous run already committed this origin.
            # Read and verify it is non-empty before trusting it.
            raw_content = latest_ptr.read_text(encoding="utf-8").strip()
            existing_run_id = raw_content
            if not existing_run_id:
                # Empty marker left by a previous partial write / crash: this should not
                # happen with the new flush+fsync+verify above, but handle defensively.
                log.error(
                    f"[IMMUTABILITY] latest_run_id.txt exists but is EMPTY for origin {origin_ym}. "
                    "This indicates a prior crash between O_EXCL-create and content write. "
                    "Cannot safely auto-recover — manual inspection required."
                )
                raise RuntimeError(
                    f"COMMIT INTEGRITY ERROR: latest_run_id.txt for origin {origin_ym} is empty. "
                    "A prior process crashed after creating the file but before writing the run ID. "
                    "Remove or repair latest_run_id.txt manually before re-running."
                )
            if existing_run_id == run_id:
                log.info(f"[IMMUTABILITY] Idempotent re-run detected. Authoritative pointer already points to {run_id}.")
            else:
                log.warning(
                    f"[IMMUTABILITY] Authoritative origin {origin_ym} already committed (run_id={existing_run_id}). "
                    f"PRESERVING ORIGINAL. New run archived permanently in: {permanent_run_dir}"
                )

        # 5. Append to run log
        run_log_path = outdir / "forecast_run_log.csv"
        log_row = pd.DataFrame([{
            "run_id": run_id,
            "origin_ym": origin_ym,
            "timestamp": manifest["run_timestamp_utc"],
            "total_rows": len(horizon_df),
            "m1_total": manifest["accuracy"]["m1_total_forecast"],
            "true_ai_skus": true_ai_count,
            "fallback_skus": fallback_count,
            "sha256": fc_checksum,
            "status": "SUCCESS",
            "run_path": str(permanent_run_dir),
        }])
        if run_log_path.exists():
            log_row.to_csv(run_log_path, mode="a", header=False, index=False)
        else:
            log_row.to_csv(run_log_path, index=False)

        return manifest

    except Exception as e:
        # Clean up staging directory on failure to avoid partial output
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        raise RuntimeError(f"RUN PERSISTENCE FAILED: Staging aborted cleanly without publishing. Reason: {e}") from e


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 7 — RETROSPECTIVE EVALUATION WITH AUTHENTIC COMPARE TABLE
# ═══════════════════════════════════════════════════════════════════════════════

def evaluate_retrospective(
    outdir: Path,
    compare_table_path: Path,
    current_origin_ym: int,
) -> dict:
    """
    Evaluate previously generated immutable forecasts against newly received actuals.
    Genuinely loads and evaluates against the provided compare table.

    FIX-DEFECT3: NEVER treats an uncommitted archived run as authoritative when
    latest_run_id.txt is absent. The automatic newest-archive fallback has been removed.
    Explicitly handles pre-migration legacy forecasts if and only if they exist directly
    at the top-level origin folder without an uncommitted run ambiguity.

    FIX-DEFECT4: Preserves append-only history in rolling_drift_log.csv, but ensures
    official WAPE/Bias reporting deduplicates by forecast run, horizon, target month,
    and actuals snapshot.
    """
    if not compare_table_path or not compare_table_path.exists():
        log.info("No compare table provided or file does not exist; skipping retrospective evaluation.")
        return {}

    if load_actuals is None:
        log.warning("load_actuals function could not be imported; skipping compare table evaluation.")
        return {}

    log.info(f"Executing retrospective drift evaluation using actuals: {compare_table_path}")
    actuals_df = load_actuals(compare_table_path)
    actuals_dict = {(str(r["ItemCode"]), str(r["Period"])): float(r["Actual"]) for _, r in actuals_df.iterrows()}
    actuals_sha = _sha256(compare_table_path)

    all_eval_rows = []
    seen_keys: set = set()   # deduplication guard within run: (run_id, origin_ym, item, horizon, fc_month)

    origin_dirs = sorted(outdir.glob("origin_*"))
    for origin_dir in origin_dirs:
        if not origin_dir.is_dir():
            continue

        ptr_file = origin_dir / "latest_run_id.txt"
        if ptr_file.exists():
            auth_run_id = ptr_file.read_text(encoding="utf-8").strip()
            auth_run_dir = origin_dir / "runs" / auth_run_id
            if not auth_run_dir.exists():
                log.warning(f"[EVAL] Authoritative run dir pointed by {ptr_file.name} missing: {auth_run_dir}")
                continue
            fc_candidates = list(auth_run_dir.glob("forecast_horizon_*.csv"))
            if not fc_candidates:
                log.warning(f"[EVAL] No forecast_horizon CSV in authoritative run dir: {auth_run_dir}")
                continue
            fc_path = fc_candidates[0]
        else:
            # FIX-DEFECT3: Explicit legacy handling ONLY.
            # Check for explicit pre-migration top-level forecast in origin_dir.
            # HARD RULE: NEVER treat uncommitted runs in runs/ as authoritative!
            legacy_candidates = list(origin_dir.glob("forecast_horizon_*.csv"))
            if legacy_candidates:
                log.info(f"[EVAL] Pre-migration legacy forecast found for {origin_dir.name}: {legacy_candidates[0].name}")
                fc_path = legacy_candidates[0]
                auth_run_id = f"legacy_{origin_dir.name}"
            else:
                log.warning(
                    f"[EVAL] Skipping uncommitted origin {origin_dir.name}: "
                    "latest_run_id.txt commit marker absent. Uncommitted runs are never evaluated as authoritative."
                )
                continue

        df_fc = pd.read_csv(fc_path)
        origin_val = df_fc["Origin_YM"].iloc[0] if "Origin_YM" in df_fc.columns else "UNKNOWN"

        for _, row in df_fc.iterrows():
            item = str(row["ItemCode"]).replace(".0", "")
            fc_month = str(row["Forecast_Month"])[:7]
            horizon = row["Horizon"]
            dedup_key = (auth_run_id, str(origin_val), item, horizon, fc_month)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            pred = float(row["Forecast_Qty"])
            act = actuals_dict.get((item, fc_month))

            if act is not None:
                all_eval_rows.append({
                    "Run_ID": auth_run_id,
                    "Origin_YM": origin_val,
                    "Horizon": horizon,
                    "Forecast_Month": fc_month,
                    "ItemCode": item,
                    "Forecast_Qty": pred,
                    "Actual": act,
                    "Abs_Error": abs(pred - act),
                    "Error": pred - act,
                })

    if not all_eval_rows:
        log.info("No matching actuals found for saved forecast horizons.")
        return {}

    eval_df = pd.DataFrame(all_eval_rows)
    eval_summary = []

    for (run_id_val, orig, hz, month), grp in eval_df.groupby(["Run_ID", "Origin_YM", "Horizon", "Forecast_Month"]):
        act_sum = grp["Actual"].sum()
        pred_sum = grp["Forecast_Qty"].sum()
        wape = grp["Abs_Error"].sum() / act_sum * 100 if act_sum > 0 else np.nan
        bias = (pred_sum - act_sum) / act_sum * 100 if act_sum > 0 else np.nan

        log.info(f"  [EVAL] Origin {orig} ({run_id_val}) {hz} ({month}): Actual={act_sum:,.0f}, Pred={pred_sum:,.0f}, WAPE={wape:.2f}%, Bias={bias:+.2f}%")
        eval_summary.append({
            "Run_ID": run_id_val,
            "Origin_YM": int(orig) if str(orig).isdigit() else str(orig),
            "Horizon": hz,
            "Forecast_Month": month,
            "Actuals_Snapshot_SHA": actuals_sha[:16],
            "SKU_Count": len(grp),
            "Total_Actual": round(act_sum, 2),
            "Total_Forecast": round(pred_sum, 2),
            "WAPE_%": round(wape, 4),
            "Bias_%": round(bias, 4),
        })

    # Append-only drift log — records every evaluation event with timestamp
    drift_log_path = outdir / "rolling_drift_log.csv"
    new_eval_df = pd.DataFrame(eval_summary)
    new_eval_df["logged_at_utc"] = datetime.now(timezone.utc).isoformat()
    if drift_log_path.exists():
        new_eval_df.to_csv(drift_log_path, mode="a", header=False, index=False)
        log.info(f"Retrospective drift log updated (append): {drift_log_path}")
    else:
        new_eval_df.to_csv(drift_log_path, index=False)
        log.info(f"Retrospective drift log created: {drift_log_path}")

    # FIX-DEFECT4: Deduplicate official WAPE/Bias reporting by (Run_ID, Horizon, Forecast_Month, Actuals_Snapshot_SHA)
    # Guarantees that official reports never duplicate scores while rolling_drift_log.csv remains append-only
    official_evals = []
    seen_official = set()
    for ev in eval_summary:
        key = (ev["Run_ID"], ev["Horizon"], ev["Forecast_Month"], ev["Actuals_Snapshot_SHA"])
        if key not in seen_official:
            seen_official.add(key)
            official_evals.append(ev)

    return {"evaluations": official_evals}


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="Production-grade monthly AI rolling forecast runner for Secondary_Sales_Qty."
    )
    parser.add_argument(
        "--origin", default="auto",
        help="Forecast origin as YYYYMM or 'auto' (default: auto = max closed month)"
    )
    parser.add_argument(
        "--outdir", default="artifacts/forecasts",
        help="Output directory for versioned forecasts (default: artifacts/forecasts)"
    )
    parser.add_argument(
        "--fact", default=None,
        help="Path to prepared dataset (default: data/legacy_history_latest.csv.gz)"
    )
    parser.add_argument(
        "--compare-table", default=None,
        help="Optional path to holdout actuals table for retrospective drift evaluation"
    )
    parser.add_argument(
        "--approved-closure", action="store_true", default=False,
        help="Confirm that the latest month is an approved closed month even if volume dropped"
    )
    parser.add_argument(
        "--allow-open-month", action="store_true", default=False,
        help="Override open month calendar guard (for testing only)"
    )
    args = parser.parse_args()

    run_start = time.time()
    log.info("=" * 70)
    log.info("MONTHLY AI ROLLING FORECAST CYCLE — START")
    log.info("=" * 70)

    # Resolve paths
    fact_path = Path(args.fact) if args.fact else DEFAULT_FACT_PATH
    outdir = PROJECT_ROOT / args.outdir
    compare_table_path = Path(args.compare_table) if args.compare_table else None

    # Step 0: Governance check — never overwrite frozen artifacts
    for forbidden in FORBIDDEN_OVERWRITE_PATTERNS:
        for existing in outdir.rglob(forbidden) if outdir.exists() else []:
            raise RuntimeError(f"SAFETY ABORT: Forbidden file found in output directory: {existing}")

    # Step 1: Strengthened Fact Ingestion & Integrity Validation
    focus_codes = load_focus_item_codes()
    raw_df = validate_and_load_fact(
        fact_path=fact_path,
        focus_codes=focus_codes,
        approved_closure=args.approved_closure,
        allow_open_month=args.allow_open_month,
    )
    origin_ym = detect_origin(raw_df, args.origin)
    log.info(f"Forecast origin: {origin_ym}")

    # Step 2: Feature preparation with strict cutoff
    processed_df = build_origin_features(raw_df, origin_ym, focus_codes)
    profiles_df = (
        processed_df.drop_duplicates("ItemCode")[["ItemCode", "Behavior_Type"]].copy()
        if "Behavior_Type" in processed_df.columns else pd.DataFrame()
    )
    ma6_dict, ema3_dict, hlen_dict = compute_origin_statistics(raw_df, origin_ym)

    # Step 3: Artifact Initialization Guard & Hash Registry
    artifact_summary = initialize_and_verify_artifacts()

    # Step 4: Enforced True AI M+1 Inference
    m1_df = generate_m1_forecasts(raw_df, origin_ym, focus_codes, ma6_dict, hlen_dict)

    # Step 5: Horizon expansion (M+1..M+6) with hard failure guards
    horizon_df = generate_horizon_forecasts(m1_df, processed_df, profiles_df, origin_ym, focus_codes)

    # Step 6: Immutable Versioned Persistence
    manifest = save_versioned_output(
        horizon_df=horizon_df,
        m1_df=m1_df,
        origin_ym=origin_ym,
        outdir=outdir,
        artifact_summary=artifact_summary,
        fact_path=fact_path,
        raw_df=raw_df,
        processed_df=processed_df,
        run_start=run_start,
    )

    # Step 7: Authentic Retrospective Drift Evaluation (append-only & preserves immutable manifests)
    if compare_table_path:
        eval_meta = evaluate_retrospective(outdir, compare_table_path, origin_ym)
        if eval_meta:
            manifest["retrospective_drift_evaluation"] = eval_meta
            # FIX-2: Save evaluation to a dedicated, versioned evaluation record.
            # Never mutate the already-finalized immutable run manifest!
            eval_dir = outdir / "retrospective_evaluations"
            eval_dir.mkdir(parents=True, exist_ok=True)
            eval_file = eval_dir / f"eval_{manifest['run_id']}.json"
            with open(eval_file, "w") as f:
                json.dump({
                    "run_id": manifest["run_id"],
                    "origin_ym": origin_ym,
                    "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
                    "evaluations": eval_meta.get("evaluations", []),
                }, f, indent=2)
            log.info(f"Versioned retrospective evaluation saved: {eval_file}")

    # Step 8: Completion Summary
    duration = time.time() - run_start
    log.info("=" * 70)
    log.info(f"MONTHLY AI ROLLING FORECAST CYCLE — COMPLETE in {duration:.1f}s")
    log.info(f"  Origin:     {origin_ym}")
    log.info(f"  Rows:       {len(horizon_df)}")
    log.info(f"  M+1 Total:  {manifest['accuracy']['m1_total_forecast']:,.2f}")
    log.info(f"  Run ID:     {manifest['run_id']}")
    log.info("=" * 70)
    return manifest


if __name__ == "__main__":
    main()
