@echo off
setlocal
cd /d "%~dp0"
set "CHESS_PY=.venv\Scripts\python.exe"
if not exist "%CHESS_PY%" set "CHESS_PY=..\.venv\Scripts\python.exe"
if not exist "%CHESS_PY%" (
  echo Create .venv and install requirements.txt first. See README.md.
  pause
  exit /b 1
)
"%CHESS_PY%" -B -X utf8 play.py %*
if errorlevel 1 pause
