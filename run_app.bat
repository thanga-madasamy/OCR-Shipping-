@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo First run: creating Python environment and installing packages...
    py -3 -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :error
)

echo Starting Kit Box Verification on http://127.0.0.1:5000
echo iPads on the same Wi-Fi can use the address shown below (also on the System page).
echo If Windows Firewall asks, allow access on Private networks.
start "" http://127.0.0.1:5000
".venv\Scripts\python.exe" app.py
goto :eof

:error
echo.
echo Setup failed. Check that Python 3.10+ is installed and the internet is available for the first install.
pause
