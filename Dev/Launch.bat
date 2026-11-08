@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0app\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%~dp0app\.venv\Scripts\python.exe"
) else if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
) else if exist "C:\Python313\python.exe" (
    set "PYTHON_EXE=C:\Python313\python.exe"
) else (
    set "PYTHON_EXE=python"
)

if exist "%~dp0app\redroom\__init__.py" (
    set "PYTHONPATH=%~dp0app;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%~dp0;%PYTHONPATH%"
)

"%PYTHON_EXE%" -m redroom.ui.cli open %*
exit /b %ERRORLEVEL%
