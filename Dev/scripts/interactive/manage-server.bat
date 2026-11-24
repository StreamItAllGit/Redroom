@echo off
setlocal
for %%I in ("%~dp0..\..") do set "ROOT_DIR=%%~fI"
cd /d "%ROOT_DIR%"
title Redroom Server Manager (:5180)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

if exist "%ROOT_DIR%\app\python\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\app\python\python.exe"
) else if exist "%ROOT_DIR%\app\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\app\.venv\Scripts\python.exe"
) else if exist "%ROOT_DIR%\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\.venv\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)

if exist "%ROOT_DIR%\app\redroom\__init__.py" (
    set "PYTHONPATH=%ROOT_DIR%\app;%ROOT_DIR%\app\lib;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%ROOT_DIR%;%ROOT_DIR%\lib;%PYTHONPATH%"
)

:menu
cls
echo ====================================================================
echo   REDROOM SERVER MANAGER (Port :5180)
echo ====================================================================
echo.
"%PYTHON_EXE%" -m redroom.ui.cli status
echo.
echo   [1] Start Server ^& Open Redroom App Window
echo   [2] Stop Background Server ^& Tray Icon
echo   [3] Restart Background Server
echo   [4] Install Desktop ^& Start Menu Shortcuts
echo   [5] Open Persistent Logs Folder
echo   [Q] Quit
echo.
set /p choice="Select an action [1-5, Q]: "

if /I "%choice%"=="1" (
    "%PYTHON_EXE%" -m redroom.ui.cli open
    pause
    goto menu
)
if /I "%choice%"=="2" (
    "%PYTHON_EXE%" -m redroom.ui.cli stop
    pause
    goto menu
)
if /I "%choice%"=="3" (
    "%PYTHON_EXE%" -m redroom.ui.cli restart
    pause
    goto menu
)
if /I "%choice%"=="4" (
    "%PYTHON_EXE%" -m redroom.ui.cli install-shortcuts
    pause
    goto menu
)
if /I "%choice%"=="5" (
    explorer.exe "%ROOT_DIR%\logs"
    goto menu
)
if /I "%choice%"=="Q" exit /b 0
goto menu
