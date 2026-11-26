@echo off
rem Launches the tracker supervisor (uvicorn :8000 + ngrok). Keep this window open, or use the scheduled task.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-tracker.ps1"
