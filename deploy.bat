@echo off
rem Deploy code trong thu muc nay len server: chay test, khoi dong lai server em, kiem tra /health.
rem   deploy.bat               chay test roi deploy
rem   deploy.bat -SkipTests    bo qua test (khan cap)
rem   deploy.bat -AutoOn       cai tu dong deploy moi 2 phut (tac vu "Album Auto Deploy")
rem   deploy.bat -AutoOff      go tu dong deploy
setlocal
cd /d "%~dp0"
if /i "%~1"=="-AutoOn" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install-autodeploy.ps1"
  goto end
)
if /i "%~1"=="-AutoOff" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Unregister-ScheduledTask -TaskName 'Album Auto Deploy' -Confirm:$false; 'Da go tu dong deploy.'"
  goto end
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\deploy.ps1" %*
:end
echo.
pause
