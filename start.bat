@echo off
setlocal
chcp 65001 >nul

set "VENV_PY=.venv\Scripts\python.exe"
set "RUN_PY="
set "DEPS_OK=0"

if not exist "%VENV_PY%" (
  py -3 -m venv .venv 2>nul
  if errorlevel 1 (
    python -m venv .venv 2>nul
  )
)

if exist "%VENV_PY%" (
  call :check_deps "%VENV_PY%"
  if "%DEPS_OK%"=="1" set "RUN_PY=%VENV_PY%"
)

if not defined RUN_PY (
  call :check_deps "py -3"
  if "%DEPS_OK%"=="1" set "RUN_PY=py -3"
)

if not defined RUN_PY (
  call :check_deps "python"
  if "%DEPS_OK%"=="1" set "RUN_PY=python"
)

if not defined RUN_PY (
  if exist "%VENV_PY%" (
    echo [INFO] Installing requirements into .venv ...
    "%VENV_PY%" -m pip install -r requirements.txt
    call :check_deps "%VENV_PY%"
    if "%DEPS_OK%"=="1" set "RUN_PY=%VENV_PY%"
  )
)

if not defined RUN_PY (
  echo [ERROR] Flask/pypdf unavailable.
  echo [ERROR] Please install dependencies: pip install -r requirements.txt
  pause
  exit /b 1
)

%RUN_PY% quiz_parser.py build --doc-dir doc --password "Xfxz@pro!8848" --md-out data/question_bank.md --json-out data/questions.json --db-out data/quiz_store.db
if errorlevel 1 (
  echo [ERROR] Build failed.
  pause
  exit /b 1
)

echo [INFO] Open in browser: http://127.0.0.1:8000
%RUN_PY% app.py
exit /b 0

:check_deps
set "DEPS_OK=0"
%~1 -c "import flask,pypdf" >nul 2>nul
if not errorlevel 1 set "DEPS_OK=1"
exit /b 0
