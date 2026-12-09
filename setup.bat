@echo off
rem Pasang paket ke .venv lalu jalankan tes. Dipanggil dari PowerShell: .\setup.bat
rem (file .bat tidak terkena blokir Execution Policy PowerShell)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Membuat .venv ...
  py -3 -m venv .venv
  if errorlevel 1 ( echo Gagal membuat venv. Pastikan Python terpasang: py --version & pause & exit /b 1 )
)
echo Memasang paket ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo Gagal memasang paket. & pause & exit /b 1 )
if not exist ".env" copy ".env.example" ".env" >nul
echo.
echo Menjalankan tes ...
".venv\Scripts\python.exe" -m pytest -q -p no:cacheprovider
echo.
echo Selesai. Langkah berikut: isi file .env, lalu jalankan .\run.bat
pause
