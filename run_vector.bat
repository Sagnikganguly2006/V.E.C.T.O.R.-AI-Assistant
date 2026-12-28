@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" vector_master.py
) else (
  python vector_master.py
)
pause
