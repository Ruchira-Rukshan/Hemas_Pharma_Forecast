# backend/routes/forecast_route.py ---> 🌐 API

import os
import pandas as pd
from flask import Blueprint, request, jsonify

from services.forecast_service import PROJECT_ROOT

from engines.forecast_orchestrator import (
    get_dashboard,
    get_agencies,
    get_agency_dashboard,
    get_skus,
    get_skus_full,
    reload_data_now,
    reload_model_artifacts,
    refresh_model_now,
    retune_model_now,
    process_actual_raw_now,
    process_live_raw_now,
    export_forecast_latest_now,
    export_forecast_horizon_latest_now,
    get_health,
    load_candidate_v3_forecast_horizon,
    CANDIDATE_V3_PATH,
    publish_forecast_net_now,
)

forecast_bp = Blueprint("forecast", __name__)

def _legacy_export_blocked():
    """Old-model exports would overwrite the published Net_Sales_Qty forecast."""
    if os.environ.get("ALLOW_LEGACY_EXPORT", "0") == "1":
        return None
    return jsonify({"ok": False, "error": "Old-model export is retired: it would overwrite the "
                    "Net_Sales_Qty forecast. Use POST /api/forecast/publish_net. "
                    "Set ALLOW_LEGACY_EXPORT=1 to re-enable."}), 409



@forecast_bp.route("/", methods=["GET"])
def home():
    return jsonify({"message": "Forecast routes running"}), 200


@forecast_bp.route("/dashboard", methods=["POST"])
def dashboard():
    body = request.get_json(silent=True) or {}
    item_code = body.get("item_code")
    version = str(body.get("version") or request.args.get("version") or "production").lower()

    if not item_code:
        return jsonify({"success": False, "error": "item_code required"}), 400

    try:
        result = get_dashboard(item_code, version=version)
        if result is None:
            return jsonify({"success": False, "error": "Item not found"}), 404

        return jsonify({"success": True, "data": result}), 200

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@forecast_bp.route("/skus", methods=["GET"])
def skus():
    return jsonify({"skus": get_skus()}), 200


# ============================================================
# AGENCY-WISE FORECAST PAGE (business change 4) — the Forecast
# page selector now lists agencies; KPIs/charts are the same
# computations aggregated across every SKU of the agency.
# Item-wise endpoints above are kept for backward compatibility.
# ============================================================
@forecast_bp.route("/agencies", methods=["GET"])
def agencies():
    return jsonify({"agencies": get_agencies()}), 200


@forecast_bp.route("/agency_dashboard", methods=["POST"])
def agency_dashboard():
    body = request.get_json(silent=True) or {}
    agency = body.get("agency")
    version = str(body.get("version") or request.args.get("version") or "production").lower()

    if not agency:
        return jsonify({"success": False, "error": "agency required"}), 400

    try:
        result = get_agency_dashboard(agency, version=version)
        if result is None:
            return jsonify({"success": False, "error": "Agency not found"}), 404

        return jsonify({"success": True, "data": result}), 200

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================================
# CANDIDATE V3 ISOLATED PREVIEW ROUTES (Read-Only)
# ============================================================
@forecast_bp.route("/preview/v3", methods=["GET"])
def preview_v3_summary():
    """
    Returns summary metadata and integrity status for Candidate V3 frozen forecast.
    """
    try:
        import json
        df = load_candidate_v3_forecast_horizon()
        manifest_path = os.path.join(
            os.path.dirname(CANDIDATE_V3_PATH), "v3_manifest.json"
        )
        manifest_data = {}
        if os.path.exists(manifest_path):
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest_data = json.load(f)

        m1_df = df[df["Horizon"] == "M+1"]
        return jsonify({
            "ok": True,
            "version": "V3",
            "status": "FROZEN_VALIDATED",
            "forecast_origin": "2026-07-31",
            "history_base_month": "2026-07",
            "total_skus": int(df["ItemCode"].nunique()),
            "total_rows": len(df),
            "horizons": sorted(df["Horizon"].unique().tolist()),
            "forecast_months": sorted(df["Forecast_Month"].unique().tolist()),
            "m1_total_forecast_qty": round(float(m1_df["Forecast_Qty"].sum()), 2),
            "m1_formula": "50% AI Champion + 50% origin-known MA6 (eligible SKUs)",
            "later_horizon_formulas": {
                "M+2": "HYBRID_MA6_DAMPED_M2",
                "M+3": "HYBRID_EMA3_DAMPED_M3",
                "M+4": "HYBRID_MA6_DAMPED_M4",
                "M+5": "HYBRID_MA6_DAMPED_M5",
                "M+6": "HYBRID_EMA3_DAMPED_M6"
            },
            "manifest": manifest_data,
        }), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@forecast_bp.route("/preview/v3/sku/<item_code>", methods=["GET"])
def preview_v3_sku(item_code):
    """
    Returns 6-month horizon forecast for a single SKU in Candidate V3.
    """
    try:
        df = load_candidate_v3_forecast_horizon()
        item_key = str(item_code).strip().replace(".0", "")
        df["ItemCode_clean"] = df["ItemCode"].astype(str).str.replace(r"\.0$", "", regex=True)
        sku_df = df[df["ItemCode_clean"] == item_key]
        if sku_df.empty:
            return jsonify({"ok": False, "error": f"SKU {item_code} not found in Candidate V3"}), 404

        def _horizon_num(v):
            try:
                return int(str(v).replace("M+", ""))
            except Exception:
                return 999

        sku_df = sku_df.copy()
        sku_df["Horizon_Num"] = sku_df["Horizon"].apply(_horizon_num)
        sku_df = sku_df.sort_values("Horizon_Num")

        records = []
        for _, r in sku_df.iterrows():
            records.append({
                "horizon": str(r["Horizon"]),
                "forecast_month": str(r["Forecast_Month"]),
                "forecast_qty": round(float(r["Forecast_Qty"]), 2),
                "champion_model": str(r.get("Champion_Model", "")),
                "forecast_source": str(r.get("Forecast_Source", "")),
                "profile_status": str(r.get("Profile_Status", "")),
                "behavior_type": str(r.get("Behavior_Type", "")),
                "demand_state": str(r.get("Demand_State", "")),
                "history_base_month": str(r.get("History_Base_Month", "2026-07")),
            })

        return jsonify({
            "ok": True,
            "item_code": item_key,
            "version": "V3",
            "forecast_origin": "2026-07-31",
            "horizon_forecast": records,
        }), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@forecast_bp.route("/preview/v3/all", methods=["GET"])
def preview_v3_all():
    """
    Returns all 728 SKUs M+1 through M+6 forecasts from Candidate V3.
    """
    try:
        df = load_candidate_v3_forecast_horizon()
        return jsonify({
            "ok": True,
            "version": "V3",
            "forecast_origin": "2026-07-31",
            "total_records": len(df),
            "data": df.to_dict(orient="records"),
        }), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@forecast_bp.route("/reload_data", methods=["POST"])
def reload_data():
    payload, status = reload_data_now()
    return jsonify(payload), status


@forecast_bp.route("/reload_model", methods=["POST"])
def reload_model():
    payload, status = reload_model_artifacts()
    return jsonify(payload), status


@forecast_bp.route("/refresh_model", methods=["POST"])
def refresh_model():
    payload, status = refresh_model_now()
    return jsonify(payload), status


@forecast_bp.route("/retune_model", methods=["POST"])
def retune_model():
    payload, status = retune_model_now()
    return jsonify(payload), status


@forecast_bp.route("/process_actual_raw", methods=["POST"])
def process_actual_raw():
    payload, status = process_actual_raw_now()
    return jsonify(payload), status


@forecast_bp.route("/process_live_raw", methods=["POST"])
def process_live_raw():
    payload, status = process_live_raw_now()
    return jsonify(payload), status


@forecast_bp.route("/publish_net", methods=["POST"])
def publish_net():
    """Publish the latest committed Forecast_Net production run (Net_Sales_Qty)
    to the dashboard files. Body (optional): {"backfill_months": 6}"""
    body = request.get_json(silent=True) or {}
    try:
        months = int(body.get("backfill_months", 6))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "backfill_months must be an integer"}), 400
    payload, status = publish_forecast_net_now(backfill_months=months)
    return jsonify(payload), status


@forecast_bp.route("/export", methods=["POST"])
def export_forecast():
    blocked = _legacy_export_blocked()
    if blocked:
        return blocked
    payload, status = export_forecast_latest_now()
    return jsonify(payload), status


@forecast_bp.route("/export_horizon", methods=["POST"])
def export_forecast_horizon():
    blocked = _legacy_export_blocked()
    if blocked:
        return blocked
    payload, status = export_forecast_horizon_latest_now()
    return jsonify(payload), status


@forecast_bp.route("/health", methods=["GET"])
def health():
    payload, status = get_health()
    return jsonify(payload), status

@forecast_bp.route("/skus_full", methods=["GET"])
def skus_full():
    return jsonify({"skus": get_skus_full()}), 200


@forecast_bp.route("/holdout_evaluation", methods=["GET"])
def holdout_evaluation():
    """
    Returns the reproducible holdout evaluation summary against Compare table.xlsx.
    Strictly read-only; never touches training.
    """
    eval_csv = os.path.join(PROJECT_ROOT, "evaluation_reports", "canonical_eval", "aug_oct_monthly_accuracy.csv")
    sku_csv = os.path.join(PROJECT_ROOT, "evaluation_reports", "canonical_eval", "aug_oct_sku_errors.csv")
    if not os.path.exists(eval_csv):
        return jsonify({"ok": False, "message": "Evaluation report not found. Run holdout evaluation first."}), 404

    summary_df = pd.read_csv(eval_csv)
    sku_df = pd.read_csv(sku_csv) if os.path.exists(sku_csv) else pd.DataFrame()

    return jsonify({
        "ok": True,
        "summary": summary_df.to_dict(orient="records"),
        "top_overforecast": sku_df[sku_df["Error"] > 0].sort_values("Abs_Error", ascending=False).head(10).to_dict(orient="records") if not sku_df.empty else [],
        "top_underforecast": sku_df[sku_df["Error"] < 0].sort_values("Abs_Error", ascending=False).head(10).to_dict(orient="records") if not sku_df.empty else [],
        "experiment_cutoff": "2026-07",
        "evaluation_source": "Compare table.xlsx (Secondary_Sales_Qty)"
    }), 200