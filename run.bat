@echo off
rem Jalankan bot (berhenti dengan Ctrl+C). Dipanggil dari PowerShell: .\run.bat
cd /d "%~dp0"
".venv\Scripts\python.exe" -m app.main
pause
