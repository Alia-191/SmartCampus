@echo off
REM تشغيل الباك اند والداشبورد على ويندوز
cd /d %~dp0
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 0.0.0.0 --port 8000
pause
