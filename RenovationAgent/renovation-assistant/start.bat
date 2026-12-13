@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo First run: creating the environment and installing packages. This takes a few minutes...
    python -m venv .venv || (echo Python was not found. Install Python 3.10+ from python.org & pause & exit /b 1)
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || (echo Installation failed. & pause & exit /b 1)
)
if not exist ".env" copy ".env.example" ".env" >nul
".venv\Scripts\python.exe" -m agent.ui %*
pause
