@echo off
setlocal

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH.
  echo Install Python 3.8+ from https://www.python.org/downloads/
  exit /b 1
)

python server.py
