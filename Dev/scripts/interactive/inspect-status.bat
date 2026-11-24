@echo off
setlocal
for %%I in ("%~dp0..\..") do set "ROOT_DIR=%%~fI"
cd /d "%ROOT_DIR%"
title Redroom Status Inspector (:5180)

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

echo ====================================================================
echo   REDROOM ENGINE ^& DAEMON STATUS
echo ====================================================================
echo.
"%PYTHON_EXE%" -m redroom.ui.cli status
echo.
pause
exit /b 0
