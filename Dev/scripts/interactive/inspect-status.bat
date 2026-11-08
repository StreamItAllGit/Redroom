@echo off
setlocal
for %%I in ("%~dp0..\..") do set "ROOT_DIR=%%~fI"
cd /d "%ROOT_DIR%"
title Redroom Status Inspector (:5180)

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

echo ====================================================================
echo   REDROOM ENGINE ^& DAEMON STATUS
echo ====================================================================
echo.
"%PYTHON_EXE%" -m redroom.ui.cli daemon status
echo.
"%PYTHON_EXE%" -m redroom.ui.cli status
echo.
pause
exit /b 0
