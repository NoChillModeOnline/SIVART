@echo off
rem Double-click to start SIVART OS (database, API, worker and the desktop app).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-sivart.ps1"
if errorlevel 1 pause
