@echo off
setlocal enabledelayedexpansion

REM ============================================================================
REM UIT University Smart University Timetable Generator - Windows Launcher
REM Creates/activates .venv, installs requirements.txt, and launches GUI.
REM ============================================================================

cd /d "%~dp0"

set "PYTHON_CMD="
where py >nul 2>&1
if %ERRORLEVEL% equ 0 (
    py -3 --version >nul 2>&1
    if !ERRORLEVEL! equ 0 (
        set "PYTHON_CMD=py -3"
    )
)

if not defined PYTHON_CMD (
    where python >nul 2>&1
    if %ERRORLEVEL% equ 0 (
        python --version >nul 2>&1
        if !ERRORLEVEL! equ 0 (
            set "PYTHON_CMD=python"
        )
    )
)

if not defined PYTHON_CMD (
    echo [ERROR] Python 3.11+ was not found on PATH.
    echo Please install Python 3.11 or 3.12 from https://www.python.org/downloads/
    echo and check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Creating virtual environment in .venv ...
    %PYTHON_CMD% -m venv .venv
    if !ERRORLEVEL! neq 0 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Failed to activate .venv.
    pause
    exit /b 1
)

python -c "import PySide6, pdfplumber, pypdf, reportlab" >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [INFO] Installing dependencies from requirements.txt ...
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
    if !ERRORLEVEL! neq 0 (
        echo [ERROR] Dependency installation failed.
        pause
        exit /b 1
    )
)

set "PYTHONPATH=%CD%"
echo [INFO] Launching UIT Smart University Timetable Generator ...
python -m src.main %*
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE% neq 0 (
    echo [ERROR] Application exited with code %EXIT_CODE%.
    pause
)

exit /b %EXIT_CODE%
