@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || python -m venv .venv || goto fail
)
.venv\Scripts\python -m pip install -q -r requirements.txt || goto fail
start "" /b cmd /c "timeout /t 4 >nul & start http://127.0.0.1:5000"
.venv\Scripts\python app.py %*
pause
exit /b
:fail
echo.
echo Setup failed. Install Python 3.10+ from https://www.python.org and check your internet connection.
pause
