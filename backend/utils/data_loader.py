# backend/utils/data_loader.py
"""
Resilient data loading utilities for Excel and CSV files.
Provides defensive reading, case-insensitive column matching,
whitespace-stripped sheet matching, and robust ItemCode cleaning.
"""

import os
import re
import warnings
from typing import Optional, List, Union
from pathlib import Path
import pandas as pd
import numpy as np


def normalize_itemcode(val: Union[pd.Series, str, int, float]) -> Union[pd.Series, str]:
    """
    Standardize product item codes to clean strings.
    Strips trailing '.0', whitespace, and handles missing values.
    """
    if isinstance(val, pd.Series):
        return (
            val.astype(str)
            .str.strip()
            .str.replace(r"\.0$", "", regex=True)
            .replace(["nan", "None", "<NA>", ""], np.nan)
        )
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def safe_numeric(series: pd.Series, default: float = 0.0) -> pd.Series:
    """Coerce any series (including dirty currency strings or commas) to clean float."""
    if series is None or series.empty:
        return pd.Series(dtype=float)
    cleaned = (
        series.astype(str)
        .str.replace(r"[^\d\.\-]", "", regex=True)
        .replace("", np.nan)
    )
    return pd.to_numeric(cleaned, errors="coerce").fillna(default)


def find_sheet_name(excel_file: pd.ExcelFile, target_name: str) -> Optional[str]:
    """Find sheet name ignoring case and surrounding whitespace."""
    target_clean = target_name.strip().lower()
    for name in excel_file.sheet_names:
        if str(name).strip().lower() == target_clean:
            return str(name)
    return None


def safe_read_excel(
    file_path: Union[str, Path],
    sheet_name: Optional[str] = None,
    required_cols: Optional[List[str]] = None,
    optional: bool = True
) -> pd.DataFrame:
    """
    Defensively read an Excel sheet:
    - Strips whitespace and normalizes column headers
    - Matches sheet names case-insensitively
    - Verifies required columns, warning if missing
    - If file or sheet doesn't exist, gracefully returns empty DataFrame (if optional)
    """
    path_str = str(file_path)
    if not os.path.exists(path_str):
        if optional:
            warnings.warn(f"[DataLoader] Optional file not found: {path_str}", UserWarning)
            return pd.DataFrame(columns=required_cols or [])
        raise FileNotFoundError(f"[DataLoader] Required file not found: {path_str}")

    try:
        xls = pd.ExcelFile(path_str)
        actual_sheet = None
        if sheet_name is not None:
            actual_sheet = find_sheet_name(xls, sheet_name)
            if actual_sheet is None:
                msg = f"[DataLoader] Sheet '{sheet_name}' not found in {path_str}. Available: {xls.sheet_names}"
                if optional:
                    warnings.warn(msg, UserWarning)
                    return pd.DataFrame(columns=required_cols or [])
                raise ValueError(msg)
        else:
            actual_sheet = 0

        df = pd.read_excel(xls, sheet_name=actual_sheet)
    except Exception as e:
        if optional:
            warnings.warn(f"[DataLoader] Failed to read {path_str}: {e}", UserWarning)
            return pd.DataFrame(columns=required_cols or [])
        raise

    # Clean headers
    df.columns = [str(c).strip() for c in df.columns]

    # Normalize ItemCode if present
    for col_variant in ["ItemCode", "Code", "ProductId", "Item Code", "Product Code"]:
        if col_variant in df.columns and col_variant != "ItemCode":
            df["ItemCode"] = normalize_itemcode(df[col_variant])
        elif col_variant == "ItemCode":
            df["ItemCode"] = normalize_itemcode(df["ItemCode"])

    # Check required columns
    if required_cols:
        missing = [c for c in required_cols if c not in df.columns]
        if missing:
            msg = f"[DataLoader] Missing columns {missing} in {path_str} (sheet: {actual_sheet})"
            if optional:
                warnings.warn(msg, UserWarning)
            else:
                raise ValueError(msg)

    return df

