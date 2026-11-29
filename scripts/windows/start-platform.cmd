@echo off
rem Double-click to set up (first run) and start the platform. See start-platform.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-platform.ps1" %*
