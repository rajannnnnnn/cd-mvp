@echo off
rem Double-click to update this computer's ChatDeal to the latest version (it pulls the code, then rebuilds and restarts every part).
rem If you already pulled with GitHub Desktop, it is fine: pulling again changes nothing.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\update.ps1"
echo.
if errorlevel 1 (echo The update did not finish: read the red lines above.) else (echo Update finished.)
pause
