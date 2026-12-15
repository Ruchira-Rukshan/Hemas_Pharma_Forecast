@echo off
setlocal
cd /d "%~dp0"
rem Net_Sales_Qty forecaster. Usage:
rem   05_FORECAST_NET_WINDOWS.bat dev          (choose model on 2025-07..2026-06, run once)
rem   05_FORECAST_NET_WINDOWS.bat final        (one honest Aug-Oct 2026 check)
rem   05_FORECAST_NET_WINDOWS.bat production   (train on all closed months, forecast next 6)
rem   05_FORECAST_NET_WINDOWS.bat score 202610 (score a production run once its months close)
if not exist ".venv\Scripts\python.exe" (echo Run 01_SETUP_WINDOWS.bat first. & pause & exit /b 1)
set MODE=%~1
if "%MODE%"=="" set MODE=production
if /I "%MODE%"=="score" (
  ".venv\Scripts\python.exe" -m Forecast_Net.run_forecast score --origin %~2
) else (
  ".venv\Scripts\python.exe" -m Forecast_Net.run_forecast %MODE%
)
if errorlevel 1 (echo FAILED & pause & exit /b 1)
pause
