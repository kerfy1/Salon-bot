@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv
  call .venv\Scripts\activate.bat
  python -m pip install --upgrade pip
  pip install -r requirements.txt
) else (
  call .venv\Scripts\activate.bat
)
if not exist .env (
  echo [!] Nie ma pliku .env - skopiuj .env.example do .env i wpisz BOT_TOKEN
  pause
  exit /b 1
)
python bot.py
pause
