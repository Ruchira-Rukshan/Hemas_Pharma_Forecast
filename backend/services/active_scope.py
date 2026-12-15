# backend/services/active_scope.py
# Dashboard scope: ACTIVE products only (Statusnumber == 1 in data/sales.csv, today's status).
# Same rule and switch as Forecast_Net (FORECAST_ACTIVE_ONLY=0 turns it off).
# Applied where every page gets its SKU universe: focus list, budget list, SKU master.
import os
import sys

_PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT not in sys.path:
    sys.path.insert(0, _PROJECT)

_cache = {"key": None, "codes": None}


def active_only() -> bool:
    return os.environ.get("FORECAST_ACTIVE_ONLY", "1") == "1"


def active_codes() -> set:
    """Active ItemCodes as strings ('602561'); cached until sales.csv changes. Empty set = no filter."""
    path = os.path.join(_PROJECT, "data", "sales.csv")
    if not os.path.exists(path):
        return set()
    key = os.path.getmtime(path)
    if _cache["key"] != key:
        from Forecast_Net.data_prep import active_skus, load_sales
        _cache["codes"] = {str(int(c)) for c in active_skus(load_sales(path))}
        _cache["key"] = key
    return _cache["codes"]


_ucache = {"key": None, "codes": None}


def scope_mode() -> str:
    return os.environ.get("FORECAST_SCOPE", "active").strip().lower()


def universe_codes() -> set:
    """All Active products shown on the dashboard: forecast ones (sold in the last 12 closed months) plus
    dormant ones (no sales in 12 months, shown without a forecast). See Forecast_Net/scope.py.
    Independent of FocusItemCodes.xlsx and Budget.xlsx. Cached until sales.csv changes."""
    path = os.path.join(_PROJECT, "data", "sales.csv")
    if not os.path.exists(path):
        return set()
    key = os.path.getmtime(path)
    if _ucache["key"] != key:
        from Forecast_Net.data_prep import detect_last_closed, load_sales
        from Forecast_Net.scope import forecast_universe
        raw = load_sales(path)
        last, _ = detect_last_closed(raw, sorted(raw["ItemCode"].unique()), strict=False)
        codes, info = forecast_universe(raw, last)
        # Dashboard shows EVERY active product: the forecast ones plus the dormant ones
        # (no sales in 12 months; listed with no forecast, labelled DORMANT).
        _ucache["codes"] = {str(int(c)) for c in list(codes) + list(info.get("dormant", []))}
        _ucache["key"] = key
    return _ucache["codes"]


def keep_active(codes):
    """Filter a list of ItemCode strings to the dashboard scope (no-op when switched off or unknown)."""
    if not active_only():
        return codes
    act = universe_codes() if scope_mode() == "active" else active_codes()
    return [c for c in codes if str(c) in act] if act else codes
