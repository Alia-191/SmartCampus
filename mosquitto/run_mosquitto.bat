@echo off
REM Run Mosquitto with the SmartCampus config (right-click > Run as administrator)
cd /d %~dp0
net stop mosquitto >nul 2>&1
"C:\Program Files\mosquitto\mosquitto.exe" -c "%~dp0mosquitto.conf" -v
pause
