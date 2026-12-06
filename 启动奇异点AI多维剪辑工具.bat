@echo off
title 奇异点AI多维剪辑工具
cd /d "%~dp0"

if exist "奇异点AI多维剪辑工具.exe" (
  start "" "奇异点AI多维剪辑工具.exe"
  exit
)

where python >nul 2>&1
if errorlevel 1 (
  echo [错误] 未找到 python，请先安装 Python 3.10 或更高版本，并勾选"加入 PATH"。
  pause
  exit /b
)

python -c "import flask, requests" >nul 2>&1
if errorlevel 1 (
  echo [首次运行] 正在安装依赖（flask、requests）...
  python -m pip install -r requirements.txt
)

echo 正在启动 奇异点AI多维剪辑工具 ...
echo 服务地址: http://127.0.0.1:8787（浏览器将自动打开）
start "奇异点AI服务" /min cmd /k "cd /d ""%~dp0"" && python app.py"
ping -n 4 127.0.0.1 >nul
start "" http://127.0.0.1:8787
exit
