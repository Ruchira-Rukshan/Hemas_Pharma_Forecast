"""
recommendation_route.py
=======================
Flask blueprint. HTTP concerns only — all logic lives in the service.

Registered in app.py with url_prefix="/api/recommendation", so the
endpoints below resolve to:
  GET /api/recommendation/results
  GET /api/recommendation/results_by_agency
  GET /api/recommendation/licence_detail
  GET /api/recommendation/explain/<item_code>
"""

from flask import Blueprint, jsonify, request

from services.recommendation_service import (
    get_recommendations,
    get_recommendations_by_agency,
    get_licence_detail,
)
from services.agent_service import generate_sku_agent_explanation

recommendation_bp = Blueprint("recommendation", __name__)


@recommendation_bp.route("/results", methods=["GET"])
def recommendations():
    """
    Query params:
        agency        (optional) filter to one AgencyName
        min_priority  (optional) HIGH | MEDIUM
    """
    try:
        result = get_recommendations(
            agency=request.args.get("agency"),
            min_priority=request.args.get("min_priority"),
        )
        return jsonify({
            "summary": result["summary"],
            "recommendations": result["recommendations"],
            "all_items": result["all_items"],
            "factor_coverage": result["factor_coverage"],
            "kpis": result["kpis"],
            "run_meta": result["run_meta"],
        })
    except NotImplementedError as e:
        return jsonify({"error": f"data source not wired: {e}"}), 501
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@recommendation_bp.route("/results_by_agency", methods=["GET"])
def recommendations_by_agency():
    """
    Query params:
        min_priority  (optional) HIGH | MEDIUM
    """
    try:
        result = get_recommendations_by_agency(
            min_priority=request.args.get("min_priority"),
        )
        return jsonify({
            "summary": result["summary"],
            "recommendations": result["recommendations"],
            "all_agencies": result["all_agencies"],
            "factor_coverage": result["factor_coverage"],
            "kpis": result["kpis"],
            "run_meta": result["run_meta"],
        })
    except NotImplementedError as e:
        return jsonify({"error": f"data source not wired: {e}"}), 501
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@recommendation_bp.route("/licence_detail", methods=["GET"])
def licence_detail():
    """Returns every SKU with its import and registration band."""
    try:
        return jsonify(get_licence_detail())
    except NotImplementedError as e:
        return jsonify({"error": f"data source not wired: {e}"}), 501
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# AGENTIC AI DECISION SUPPORT & EXPLANATION ENDPOINT
# ============================================================
@recommendation_bp.route("/explain/<item_code>", methods=["GET"])
def explain_sku(item_code):
    """
    Agentic Reasoning Endpoint:
    Provides multi-factor causal analysis, executive narrative,
    and automated procurement/replenishment drafts for any SKU.
    """
    try:
        recs = get_recommendations()
        all_items = recs.get("all_items", [])
        found_item = None
        target_code = str(item_code).strip().replace(".0", "")
        for item in all_items:
            if str(item.get("ItemCode", "")).strip().replace(".0", "") == target_code:
                found_item = item
                break

        if not found_item:
            found_item = {"ItemCode": target_code}

        explanation = generate_sku_agent_explanation(found_item)
        return jsonify(explanation), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
