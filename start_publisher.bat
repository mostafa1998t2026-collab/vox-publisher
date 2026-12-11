@echo off
cd /d "%~dp0"
echo Starting Vox Publisher on http://127.0.0.1:4390 ...
".venv\Scripts\python.exe" run.py
pause
