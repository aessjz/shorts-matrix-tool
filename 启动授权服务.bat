@echo off
cd /d "%~dp0license_server"
echo Starting license service on http://127.0.0.1:8790 ...
python app.py
pause
