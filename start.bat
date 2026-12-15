@echo off
echo ===================================================
echo Starting Agentic AI for Pharma Stockout Prevention
echo ===================================================

cd /d "%~dp0"

echo [1/2] Starting Flask Backend on http://127.0.0.1:5001...
start "Pharma Backend" cmd /k "cd backend && set PYTHONIOENCODING=utf-8&& python app.py"

timeout /t 3 /nobreak >nul

echo [2/2] Starting Vite Dashboard on http://localhost:5173...
start "Pharma Dashboard" cmd /k "cd Dashboard && npm run dev"

echo.
echo Both services are starting!
echo Open your browser to: http://localhost:5173
echo ===================================================

