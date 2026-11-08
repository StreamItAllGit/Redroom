@echo off
setlocal
for %%I in ("%~dp0..\..") do set "ROOT_DIR=%%~fI"
cd /d "%ROOT_DIR%"
title Redroom Server Manager (:5180)

if exist "%ROOT_DIR%\app\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\app\.venv\Scripts\python.exe"
) else if exist "%ROOT_DIR%\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\.venv\Scripts\python.exe"
) else if exist "C:\Python313\python.exe" (
    set "PYTHON_EXE=C:\Python313\python.exe"
) else (
    set "PYTHON_EXE=python"
)

if exist "%ROOT_DIR%\app\redroom\__init__.py" (
    set "PYTHONPATH=%ROOT_DIR%\app;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%ROOT_DIR%;%PYTHONPATH%"
)

:menu
cls
echo ====================================================================
echo   REDROOM SERVER MANAGER (Port :5180)
echo ====================================================================
echo.
"%PYTHON_EXE%" -m redroom.ui.cli daemon status
echo.
echo   [1] Start Server ^& Open Redroom App Window
echo   [2] Stop Background Server ^& Tray Icon
echo   [3] Restart Background Server
echo   [4] Enable Windows Login Autostart
echo   [5] Disable Windows Login Autostart
echo   [6] Open Persistent Logs Folder
echo   [Q] Quit
echo.
set /p choice="Select an action [1-6, Q]: "

if /I "%choice%"=="1" (
    "%PYTHON_EXE%" -m redroom.ui.cli open
    pause
    goto menu
)
if /I "%choice%"=="2" (
    "%PYTHON_EXE%" -m redroom.ui.cli daemon stop
    pause
    goto menu
)
if /I "%choice%"=="3" (
    "%PYTHON_EXE%" -m redroom.ui.cli daemon restart
    pause
    goto menu
)
if /I "%choice%"=="4" (
    "%PYTHON_EXE%" -m redroom.ui.cli daemon autostart --enable
    pause
    goto menu
)
if /I "%choice%"=="5" (
    "%PYTHON_EXE%" -m redroom.ui.cli daemon autostart --disable
    pause
    goto menu
)
if /I "%choice%"=="6" (
    explorer.exe "%ROOT_DIR%\logs"
    goto menu
)
if /I "%choice%"=="Q" exit /b 0
goto menu
