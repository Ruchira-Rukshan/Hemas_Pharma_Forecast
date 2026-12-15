# backend/app.py

import os
import sys

# Windows consoles are often cp1252 and crash on characters such as the arrow in log messages.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
for p in (BASE_DIR, PROJECT_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

def _check_environment():
    """Print which Python runs the backend and warn about missing packages (a common cause of HTTP 500)."""
    print(f"[BACKEND] Python: {sys.executable}")
    for mod in ("openpyxl", "lightgbm", "flask_cors"):
        try:
            __import__(mod)
        except Exception as exc:
            print(f"[BACKEND] WARNING: '{mod}' cannot be imported ({exc}). "
                  f"Run:  \"{sys.executable}\" -m pip install {mod.replace('_', '-')}")


_check_environment()

from flask import Flask, jsonify, request
from flask_cors import CORS

from routes.forecast_route import forecast_bp
from routes.risk_route import risk_bp
from routes.recommendation_route import recommendation_bp
from routes.horizon_route import horizon_bp
from routes.insights_route import insights_bp

def create_app():
    app = Flask(__name__)
    CORS(app,
        resources={r"/api/*": {
            "origins": [
                "http://localhost:5173",
                "http://127.0.0.1:5173",
            ]
        }})

    app.register_blueprint(forecast_bp, url_prefix="/api/forecast")
    app.register_blueprint(risk_bp, url_prefix="/api/risk")
    app.register_blueprint(recommendation_bp, url_prefix="/api/recommendation")
    app.register_blueprint(horizon_bp, url_prefix="/api/horizon")
    app.register_blueprint(insights_bp, url_prefix="/api/insights")

    @app.route("/api/health", methods=["GET"])
    def api_health():
        return jsonify({
            "ok": True,
            "status": "HEALTHY",
            "service": "Hemas Pharma AI Decision Engine",
            "version": "2.0",
        }), 200

    @app.errorhandler(404)
    def handle_404(e):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": f"Endpoint not found: {request.path}", "status": 404}), 404
        return e

    @app.errorhandler(500)
    def handle_500(e):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Internal server error", "details": str(e), "status": 500}), 500
        return e

    @app.route("/")
    def index():
        return """<!DOCTYPE html>
<html>
<head>
    <title>Hemas Pharma AI Backend</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; padding: 40px; background: #f8fafc; color: #1e293b; }
        .card { background: white; padding: 32px; border-radius: 12px; max-width: 650px; margin: 40px auto; box-shadow: 0 4px 12px rgba(0,0,0,0.08); }
        h1 { color: #0284c7; margin-top: 0; font-size: 24px; }
        .btn { display: inline-block; background: #0284c7; color: white; padding: 12px 24px; border-radius: 8px; text-decoration: none; font-weight: 600; margin: 16px 0; }
        .btn:hover { background: #0369a1; }
        code { background: #f1f5f9; padding: 3px 6px; border-radius: 4px; font-size: 13px; color: #0f172a; }
        ul { line-height: 1.8; margin-top: 12px; }
        a { color: #0284c7; }
    </style>
</head>
<body>
    <div class="card">
        <h1>🏥 Hemas Pharma AI — API Backend</h1>
        <p>This is the <strong>Backend API server (Port 5001)</strong>.</p>
        <p>The interactive dashboard UI runs on port <strong>5173</strong>:</p>
        <p><a class="btn" href="http://localhost:5173">👉 Open Dashboard (localhost:5173)</a></p>
        <hr style="border:none;border-top:1px solid #e2e8f0;margin:24px 0;" />
        <h3>Available API Endpoints:</h3>
        <ul>
            <li><a href="/api/forecast/health"><code>/api/forecast/health</code></a> — Health status & loaded models</li>
            <li><a href="/api/risk/results"><code>/api/risk/results</code></a> — Stockout risk classification</li>
            <li><a href="/api/horizon/results"><code>/api/horizon/results</code></a> — Horizon risk projection</li>
            <li><a href="/api/recommendation/results"><code>/api/recommendation/results</code></a> — Replenishment recommendations</li>
            <li><a href="/api/insights/results"><code>/api/insights/results</code></a> — Agency performance & budget</li>
        </ul>
    </div>
</body>
</html>"""

    return app

app = create_app()

if __name__ == "__main__":
    # The auto-reloader restarted the server in the middle of long requests (e.g. "Run Engine"),
    # because new .pyc files appear while the engine runs -> the page got an empty reply.
    # Debug mode and the reloader are now OFF by default; BACKEND_DEBUG=1 turns them back on for development.
    _debug = os.environ.get("BACKEND_DEBUG", "0") == "1"
    app.run(debug=_debug, use_reloader=_debug, port=5001, threaded=True)