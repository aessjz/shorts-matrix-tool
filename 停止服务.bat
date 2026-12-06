@echo off
cd /d "%~dp0"
if exist data\server.pid (
  set /p PID=<data\server.pid
  taskkill /F /PID %PID% >nul 2>&1
  del data\server.pid >nul 2>&1
  echo 服务已停止。
) else (
  echo 未找到服务进程文件（服务可能未启动）。
)
pause
