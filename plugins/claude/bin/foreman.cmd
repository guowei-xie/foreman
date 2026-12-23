@echo off
rem Windows entry for the /cards panel. Bash uses the "foreman" script next to this file.
setlocal
set "PY="
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
if defined FOREMAN_PYTHON call :try "%FOREMAN_PYTHON%"
if not defined PY call :try py -3
if not defined PY call :try python
if not defined PY call :try python3
if not defined PY for /f "delims=" %%P in ('uv python find "3.10+" 2^>nul') do if not defined PY call :try "%%P"
if not defined PY (
  echo NEED_PYTHON: Python 3.10+ not found. Run /foreman:setup to install it. 1>&2
  exit /b 3
)
%PY% "%~dp0start.py" %*
exit /b %errorlevel%

:try
%* -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if not errorlevel 1 set PY=%*
exit /b 0
