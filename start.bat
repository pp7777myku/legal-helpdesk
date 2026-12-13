@echo off
setlocal
cd /d "%~dp0"
python -B -c "import sys; sys.exit(sys.version_info < (3,8))"
if errorlevel 1 (
  echo Python 3.8 or newer is required and must be on PATH.
  exit /b 1
)
python -B -m backend.server %*
set "LEGAL_EXIT=%errorlevel%"
if not "%LEGAL_EXIT%"=="0" echo Legal Helpdesk could not start. See the error above.
exit /b %LEGAL_EXIT%
