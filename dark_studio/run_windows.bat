@echo off
setlocal
cd /d "%~dp0.."
if not exist ".venv-studio\Scripts\python.exe" (
  py -3.11 -m venv .venv-studio
  call .venv-studio\Scripts\python.exe -m pip install -r dark_studio\requirements.txt
)
call .venv-studio\Scripts\python.exe dark_studio\app.py %*
