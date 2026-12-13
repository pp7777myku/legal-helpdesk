@echo off
setlocal
cd /d "%~dp0"
python -B -m tests.evaluate %*
if errorlevel 1 exit /b %errorlevel%
if /I "%~1"=="--unit-only" exit /b 0
python -B -m tests.http_check
exit /b %errorlevel%
