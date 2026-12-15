@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run setup first. & pause & exit /b 1)
".venv\Scripts\python.exe" tools\check_latest_run.py
pause
