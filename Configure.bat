@echo off
setlocal
pushd "%~dp0" || exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\launch.ps1" -Mode live -Action Configure
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo Check Docker Desktop, README.txt and any errors above.
  pause
)
popd
exit /b %RC%
