@echo off
title Daily Fuel ^& Iron (Meals, Groceries ^& Gym)
cd /d "%~dp0"
echo Starting Daily Fuel ^& Iron at http://127.0.0.1:8761 ...
start "" "http://127.0.0.1:8761"
python server.py
pause
