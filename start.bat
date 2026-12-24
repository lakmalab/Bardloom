@echo off
cd /d "%~dp0"
if not exist .venv (
  echo First run: creating Python environment...
  python -m venv .venv
)
call .venv\Scripts\activate
pip install -q -r requirements.txt
start "" /b cmd /c "timeout /t 3 >nul & start http://127.0.0.1:7860"
python app.py
pause
