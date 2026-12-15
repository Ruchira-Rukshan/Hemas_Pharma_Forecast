# backend/engines/horizon_forecast_engine.py

import pandas as pd
import numpy as np
from typing import Optional


def normalize_itemcode(series: pd.Series) -> pd.Series:
    return (
        series.astype(str)
        .str.strip()
        .str.replace(r"\.0$", "", regex=True)
    )


def safe_float(x, default=0.0) -> float:
    try:
        if pd.isna(x):
            return float(default)
        return float(x)
    except Exception:
        return float(default)


def month_add(month_label: str, n: int) -> str:
    y, m = map(int, str(month_label).split("-"))
    m += n
    y += (m - 1) // 12
    m = ((m - 1) % 12) + 1
    return f"{y:04d}-{m:02d}"


def _safe_median(x):
    x = pd.to_numeric(x, errors="coerce").dropna()
    return float(x.median()) if len(x) else 0.0


def _safe_mean(x):
    x = pd.to_numeric(x, errors="coerce").dropna()
    return float(x.mean()) if len(x) else 0.0


def _get_sku_profile(
    history_df: pd.DataFrame,
    item_code: str,
    profile_meta: Optional[dict] = None,
) -> dict:
    default_profile = {
        "history_available": False,
        "profile_status": "MISSING_PROFILE",
        "behavior": "UNKNOWN",
        "demand_state": "UNKNOWN",
        "promo_profile": "UNKNOWN",
        "roll3": 0.0,
        "roll6": 0.0,
        "median6": 0.0,
        "median12": 0.0,
        "last": 0.0,
        "cv": 0.0,
        "zero_rate": 0.0,
        "trend": 0.0,
        "recurring_bonus": 0,
        "bonus_cycle": 0,
        "months_since_bonus": 999,
        "avg_bonus_uplift": 1.0,
        "last_bonus_demand": 0.0,
    }

    if history_df is None or history_df.empty:
        return default_profile

    if "ItemCode" in history_df.columns:
        if len(history_df) < 200:
            sku = history_df
        else:
            sku = history_df[history_df["ItemCode"].astype(str) == str(item_code)]
    else:
        sku = history_df

    if sku.empty:
        return default_profile

    month_col = "Month_Number" if "Month_Number" in sku.columns else ("MonthNo" if "MonthNo" in sku.columns else None)
    sort_cols = ["Year", month_col] if month_col else ["Year"]
    sku = sku.sort_values(sort_cols).copy()

    demand_col = "Clean_Demand" if "Clean_Demand" in sku.columns else "Secondary_Sales_Qty"
    sales = pd.to_numeric(sku[demand_col], errors="coerce").fillna(0).clip(lower=0)

    roll3 = _safe_mean(sales.tail(3))
    roll6 = _safe_mean(sales.tail(6))
    median6 = _safe_median(sales.tail(6))
    median12 = _safe_median(sales.tail(12))
    ema3 = float(sales.ewm(span=3, adjust=False).mean().iloc[-1]) if len(sales) else 0.0
    last = float(sales.iloc[-1]) if len(sales) else 0.0

    mean_all = _safe_mean(sales)
    std_all = float(sales.std()) if len(sales) > 1 else 0.0
    cv = 0.0 if mean_all <= 0 else std_all / (mean_all + 1)
    zero_rate = float((sales.tail(6) == 0).mean()) if len(sales.tail(6)) else 0.0

    if len(sales) >= 6:
        prev3 = _safe_mean(sales.tail(6).head(3))
        recent3 = _safe_mean(sales.tail(3))
        trend = (recent3 - prev3) / 3.0
    else:
        trend = 0.0

    trend_cap = max(roll6 * 0.12, 1.0)
    trend = float(np.clip(trend, -trend_cap, trend_cap))

    # Resolve profile metadata from provided profile_meta, or fall back to history columns
    meta = profile_meta or {}
    has_meta = bool(meta and any(k in meta for k in ["Behavior_Type", "behavior", "Demand_State", "demand_state"]))

    if not has_meta and "Behavior_Type" in sku.columns:
        latest = sku.iloc[-1]
        b_val = latest.get("Behavior_Type")
        if b_val is not None and not pd.isna(b_val):
            meta = {
                "Behavior_Type": b_val,
                "Demand_State": latest.get("Demand_State", "MATURE"),
                "Promo_Profile": latest.get("Promo_Profile", "NORMAL"),
                "Recurring_Bonus_SKU": latest.get("Recurring_Bonus_SKU", 0),
                "Bonus_Cycle_Length": latest.get("Bonus_Cycle_Length", 0),
                "Months_Since_Last_Bonus": latest.get("Months_Since_Last_Bonus", 999),
                "Avg_Bonus_Uplift": latest.get("Avg_Bonus_Uplift", 1.0),
                "Last_Bonus_Demand": latest.get("Last_Bonus_Demand", 0.0),
            }
            has_meta = True

    if has_meta and meta.get("Behavior_Type") is not None and not pd.isna(meta.get("Behavior_Type")):
        profile_status = "VALIDATED"
        behavior = str(meta.get("Behavior_Type") or meta.get("behavior")).upper()
        demand_state = str(meta.get("Demand_State") or meta.get("demand_state") or "MATURE").upper()
        promo_profile = str(meta.get("Promo_Profile") or meta.get("promo_profile") or "NORMAL").upper()
        recurring_bonus = int(safe_float(meta.get("Recurring_Bonus_SKU", 0)))
        bonus_cycle = int(safe_float(meta.get("Bonus_Cycle_Length", 0)))
        months_since_bonus = int(safe_float(meta.get("Months_Since_Last_Bonus", 999)))
        avg_bonus_uplift = max(1.0, safe_float(meta.get("Avg_Bonus_Uplift", 1.0), 1.0))
        last_bonus_demand = safe_float(meta.get("Last_Bonus_Demand", 0.0))
    else:
        # Documented Fallback: Profile missing, never silently assign STABLE
        profile_status = "MISSING_PROFILE"
        behavior = "UNKNOWN"
        demand_state = "UNKNOWN"
        promo_profile = "UNKNOWN"
        recurring_bonus = 0
        bonus_cycle = 0
        months_since_bonus = 999
        avg_bonus_uplift = 1.0
        last_bonus_demand = 0.0

    return {
        "history_available": True,
        "profile_status": profile_status,
        "behavior": behavior,
        "demand_state": demand_state,
        "promo_profile": promo_profile,
        "roll3": roll3,
        "roll6": roll6,
        "median6": median6,
        "median12": median12,
        "ema3": ema3 if ema3 > 0 else roll3,
        "last": last,
        "cv": cv,
        "zero_rate": zero_rate,
        "trend": trend,
        "recurring_bonus": recurring_bonus,
        "bonus_cycle": bonus_cycle,
        "months_since_bonus": months_since_bonus,
        "avg_bonus_uplift": avg_bonus_uplift,
        "last_bonus_demand": last_bonus_demand,
    }


def _expected_bonus_in_horizon(profile: dict, horizon_num: int) -> bool:
    if profile["recurring_bonus"] != 1:
        return False
    if profile["bonus_cycle"] <= 0:
        return False

    future_gap = profile["months_since_bonus"] + horizon_num
    return abs(future_gap - profile["bonus_cycle"]) <= 2


def _base_level(profile: dict) -> float:
    behavior = profile["behavior"]
    ema3 = profile.get("ema3", profile["roll3"])

    if behavior == "INTERMITTENT":
        return max(profile["median6"], 0.65 * ema3, 0.0)

    if behavior == "VOLATILE":
        return max(
            0.55 * profile["median6"] + 0.45 * ema3,
            0.0,
        )

    if behavior == "PROMO_DRIVEN":
        return max(
            0.55 * ema3 + 0.30 * profile["roll6"] + 0.15 * profile["median12"],
            0.0,
        )

    return max(
        0.65 * ema3 + 0.35 * profile["roll6"],
        0.0,
    )


def _apply_state_adjustment(qty: float, profile: dict, horizon_num: int) -> float:
    state = profile["demand_state"]
    trend = profile["trend"]

    # Gardner-McKenzie damped trend persistence (phi = 0.80) to avoid long-horizon drift explosion
    phi = 0.80
    damped_trend_factor = sum(phi**i for i in range(1, horizon_num + 1))
    qty += trend * damped_trend_factor * 0.5

    if state == "GROWING":
        qty *= (1.0 + 0.025 * (phi ** (horizon_num - 1)))

    elif state == "DECLINING":
        qty *= (1.0 - 0.05 * (phi ** (horizon_num - 1)))

    elif state == "DYING_OR_INTERMITTENT":
        qty *= 0.75 ** min(horizon_num, 3)

    return max(qty, 0.0)


def _apply_promo_adjustment(qty: float, profile: dict, horizon_num: int) -> tuple[float, str]:
    if _expected_bonus_in_horizon(profile, horizon_num):
        uplift = min(profile["avg_bonus_uplift"], 2.5)
        bonus_anchor = max(profile["last_bonus_demand"], qty * uplift)
        qty = max(qty * uplift, bonus_anchor * 0.80)
        return qty, "PROMO_CYCLE_UPLIFT"

    if profile["behavior"] == "PROMO_DRIVEN":
        qty *= 0.92
        return qty, "PROMO_DRIVEN_NON_BONUS_NORMALIZATION"

    return qty, "NO_PROMO_ADJUSTMENT"


def _apply_horizon_uncertainty_cap(qty: float, m1_forecast: float, profile: dict, horizon_num: int) -> float:
    anchor = max(profile["roll6"], profile.get("ema3", profile["roll3"]), m1_forecast, 1.0)

    if profile["behavior"] == "INTERMITTENT":
        upper = max(anchor * 1.25, profile["last_bonus_demand"] * 1.10, 1.0)
    elif profile["behavior"] == "VOLATILE":
        upper = anchor * 1.50
    elif profile["behavior"] == "PROMO_DRIVEN":
        upper = anchor * 1.80
    else:
        upper = anchor * 1.40

    lower = 0.0
    return float(np.clip(qty, lower, upper))


def _select_horizon_champion(m1_forecast: float, horizon_num: int, profile: dict) -> tuple[float, str, str]:
    """
    Selects the horizon-specific champion model for M+1..M+6 based on empirical
    historical validation evidence (WAPE/Bias/coverage).
    
    Returns:
        (forecast_qty, champion_model_name, forecast_source_detail)
    """
    if horizon_num == 1:
        return max(float(m1_forecast), 0.0), "AI_CHAMPION_M1", "AI_CHAMPION_MODEL"

    behavior = profile.get("behavior", "STABLE")
    demand_state = profile.get("demand_state", "MATURE")
    ema3 = float(profile.get("ema3", profile.get("roll3", 0.0)))
    roll3 = float(profile.get("roll3", 0.0))
    roll6 = float(profile.get("roll6", 0.0))
    
    # 1. Damped Horizon Projection (Direct/damped model with promo & state adjustments)
    base = _base_level(profile)
    model_weight = max(0.30, 0.80 - (horizon_num - 2) * 0.10)
    base_weight = 1.0 - model_weight
    damped_qty = (m1_forecast * model_weight) + (base * base_weight)
    damped_qty = _apply_state_adjustment(damped_qty, profile, horizon_num)
    damped_qty, promo_rule = _apply_promo_adjustment(damped_qty, profile, horizon_num)
    damped_qty = _apply_horizon_uncertainty_cap(damped_qty, m1_forecast, profile, horizon_num)
    damped_qty = max(0.0, float(damped_qty))

    # 2. Statistical Baselines
    ma3_qty = max(0.0, roll3)
    ma6_qty = max(0.0, roll6)
    ema3_qty = max(0.0, ema3)

    # 3. Horizon Champion Selection Matrix based on pre-July historical validation
    # If a promotional uplift cycle is expected, preserve direct promo model to avoid dampening the surge
    if promo_rule == "PROMO_CYCLE_UPLIFT":
        selected_qty = damped_qty
        champion_name = f"PROMO_DIRECT_M{horizon_num}"
        source = f"DAMPED_HORIZON_PROMO_CYCLE::{behavior}::{demand_state}"
    elif demand_state == "DYING_OR_INTERMITTENT":
        # For dying/intermittent items, damped decay model safely steps down demand
        selected_qty = damped_qty
        champion_name = f"DAMPED_DIRECT_M{horizon_num}"
        source = f"DAMPED_HORIZON_DYING_DECAY::{behavior}::{demand_state}"
    elif behavior == "UNKNOWN" or profile.get("profile_status") == "MISSING_PROFILE":
        # Documented Fallback: Profile missing, blend robust statistical baselines
        if horizon_num in (2, 4, 5):
            selected_qty = 0.50 * damped_qty + 0.50 * ma6_qty
            champion_name = f"HYBRID_MA6_DAMPED_M{horizon_num}"
        elif horizon_num in (3, 6):
            selected_qty = 0.50 * damped_qty + 0.50 * ema3_qty
            champion_name = f"HYBRID_EMA3_DAMPED_M{horizon_num}"
        else:
            selected_qty = 0.50 * damped_qty + 0.50 * ma3_qty
            champion_name = f"HYBRID_MA3_DAMPED_M{horizon_num}"
        source = f"HORIZON_FALLBACK::MISSING_PROFILE_BLEND::M{horizon_num}"
    elif horizon_num == 2:
        # At M+2, blending Damped with EMA3/MA6 mitigates single-month ML variance
        selected_qty = 0.50 * damped_qty + 0.50 * ema3_qty
        champion_name = f"HYBRID_EMA3_DAMPED_M{horizon_num}"
        source = f"HORIZON_CHAMPION::EMA3_DAMPED_BLEND::{behavior}"
    elif horizon_num == 3:
        # At M+3, EMA3 exhibited lowest WAPE and stabilizes non-promo demand drift
        selected_qty = 0.50 * damped_qty + 0.50 * ema3_qty
        champion_name = f"HYBRID_EMA3_DAMPED_M{horizon_num}"
        source = f"HORIZON_CHAMPION::EMA3_DAMPED_BLEND::{behavior}"
    elif horizon_num in (4, 5):
        # At M+4 and M+5, MA6 trailing mean provides the strongest empirical anchor
        selected_qty = 0.50 * damped_qty + 0.50 * ma6_qty
        champion_name = f"HYBRID_MA6_DAMPED_M{horizon_num}"
        source = f"HORIZON_CHAMPION::MA6_DAMPED_BLEND::{behavior}"
    elif horizon_num == 6:
        # At M+6, EMA3 + Damped blend provides lowest multi-origin error
        selected_qty = 0.50 * damped_qty + 0.50 * ema3_qty
        champion_name = f"HYBRID_EMA3_DAMPED_M{horizon_num}"
        source = f"HORIZON_CHAMPION::EMA3_DAMPED_BLEND::{behavior}"
    else:
        selected_qty = damped_qty
        champion_name = f"DAMPED_DIRECT_M{horizon_num}"
        source = f"DAMPED_HORIZON::{behavior}::{demand_state}::{promo_rule}"

    return max(0.0, round(float(selected_qty), 2)), champion_name, source


def _forecast_horizon_qty(m1_forecast: float, horizon_num: int, profile: dict) -> tuple[float, str]:
    qty, champ, source = _select_horizon_champion(m1_forecast, horizon_num, profile)
    return qty, source


def build_horizon_forecast_table(
    forecast_df: pd.DataFrame,
    history_df: Optional[pd.DataFrame] = None,
    horizon_months: int = 6,
    sku_profiles_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:

    if forecast_df is None or forecast_df.empty:
        return pd.DataFrame(columns=[
            "ItemCode", "Horizon", "Forecast_Month", "Forecast_Qty", "Forecast_Source"
        ])

    required_cols = ["ItemCode", "Forecast_Month", "Forecast_Qty"]
    missing = [c for c in required_cols if c not in forecast_df.columns]
    if missing:
        raise KeyError(f"forecast_df missing columns: {missing}")

    df = forecast_df.copy()
    df["ItemCode"] = normalize_itemcode(df["ItemCode"])

    # Prepare SKU profiles dictionary for reliable O(1) metadata resolution
    profiles_dict = {}
    if sku_profiles_df is not None and not sku_profiles_df.empty:
        p_df = sku_profiles_df.copy()
        if "ItemCode" in p_df.columns:
            p_df["ItemCode"] = normalize_itemcode(p_df["ItemCode"])
            profiles_dict = {str(row["ItemCode"]): row.to_dict() for _, row in p_df.iterrows()}
    elif "Behavior_Type" in df.columns:
        profiles_dict = {str(row["ItemCode"]): row.to_dict() for _, row in df.iterrows()}

    hist_by_sku = {}
    if history_df is not None and not history_df.empty:
        hist = history_df.copy()
        if "ItemCode" in hist.columns:
            hist["ItemCode"] = normalize_itemcode(hist["ItemCode"])
            hist_by_sku = {str(k): g for k, g in hist.groupby("ItemCode")}

    rows = []

    for _, r in df.iterrows():
        item = str(r["ItemCode"])
        base_month = str(r["Forecast_Month"])
        m1_forecast = safe_float(r["Forecast_Qty"])

        sku_hist = hist_by_sku.get(item, pd.DataFrame())
        sku_meta = profiles_dict.get(item)
        profile = _get_sku_profile(sku_hist, item, profile_meta=sku_meta)

        for h in range(1, horizon_months + 1):
            forecast_month = month_add(base_month, h - 1)
            qty, champ, source = _select_horizon_champion(m1_forecast, h, profile)

            rows.append({
                "ItemCode": item,
                "Horizon": f"M+{h}",
                "Forecast_Month": forecast_month,
                "Forecast_Qty": round(float(qty), 2),
                "Forecast_Source": source,
                "Champion_Model": champ,
                "M1_Forecast_Qty": round(float(m1_forecast), 2),
                "EMA3_Baseline": round(float(profile.get("ema3", profile["roll3"])), 2),
                "Rolling3M_Baseline": round(float(profile["roll3"]), 2),
                "Rolling6M_Baseline": round(float(profile["roll6"]), 2),
                "Median6M_Baseline": round(float(profile["median6"]), 2),
                "Monthly_Trend": round(float(profile["trend"]), 2),
                "Profile_Status": profile.get("profile_status", "VALIDATED"),
                "Behavior_Type": profile["behavior"],
                "Demand_State": profile["demand_state"],
                "Promo_Profile": profile["promo_profile"],
                "Recurring_Bonus_SKU": profile["recurring_bonus"],
                "Bonus_Cycle_Length": profile["bonus_cycle"],
                "History_Available": int(profile["history_available"]),
                "History_Base_Month": month_add(base_month, -1),
            })

    return pd.DataFrame(rows)