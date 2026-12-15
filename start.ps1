# Start both Flask Backend and Vite Dashboard
Write-Host "===================================================" -ForegroundColor Cyan
Write-Host "Starting Agentic AI for Pharma Stockout Prevention" -ForegroundColor Green
Write-Host "===================================================" -ForegroundColor Cyan

$root = $PSScriptRoot

Write-Host "`n[1/2] Starting Flask Backend on http://127.0.0.1:5001..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\backend'; python app.py"

Start-Sleep -Seconds 3

Write-Host "`n[2/2] Starting Vite Dashboard on http://localhost:5173..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\Dashboard'; npm run dev"

Write-Host "`nBoth services started!" -ForegroundColor Green
Write-Host "Open your browser to: http://localhost:5173" -ForegroundColor Cyan
Write-Host "===================================================" -ForegroundColor Cyan

