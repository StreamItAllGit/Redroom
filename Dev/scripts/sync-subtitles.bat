@echo off
setlocal EnableDelayedExpansion
title Redroom Subtitle Backfill Sync

echo ========================================================
echo Redroom Multi-Drive Subtitle Sync
echo Scans ready Media\ folders to copy Master.srt to sibling drives.
echo ========================================================
echo.

set "NO_PAUSE=0"
set "MEDIA_ROOTS="
for %%A in (%*) do (
    if /I "%%~A"=="--no-pause" (
        set "NO_PAUSE=1"
    ) else if exist "%%~A" (
        set "MEDIA_ROOTS=!MEDIA_ROOTS! "%%~A""
    )
)

if not defined MEDIA_ROOTS (
    for /f "usebackq delims=" %%R in (`powershell -NoProfile -Command "[System.IO.DriveInfo]::GetDrives() | Where-Object { $_.IsReady -and ($_.DriveType -in 'Fixed','Removable','Network') } | ForEach-Object { $m = Join-Path $_.RootDirectory.FullName 'Media'; if (Test-Path -LiteralPath $m) { $m } }"`) do (
        set "MEDIA_ROOTS=!MEDIA_ROOTS! "%%~R""
    )
)

if not defined MEDIA_ROOTS (
    echo No ready Media directories discovered.
    if "%NO_PAUSE%"=="0" pause
    exit /b 0
)

set /a COPIED_COUNT=0
set /a SHOW_COUNT=0

for %%M in (%MEDIA_ROOTS%) do (
    if exist "%%~M" (
        echo Scanning %%~M...
        for /f "delims=" %%S in ('dir /b /ad "%%~M" 2^>nul') do (
            set "SHOW_NAME=%%S"
            set "MASTER_FOUND="
            set "MASTER_HI_FOUND="

            for %%P in (%MEDIA_ROOTS%) do (
                if exist "%%~P\%%S\Master.srt" set "MASTER_FOUND=%%~P\%%S\Master.srt"
                if exist "%%~P\%%S\Master-HI.srt" set "MASTER_HI_FOUND=%%~P\%%S\Master-HI.srt"
            )

            if defined MASTER_FOUND (
                set /a SHOW_COUNT+=1
                for %%T in (%MEDIA_ROOTS%) do (
                    if exist "%%~T\%%S" (
                        if not exist "%%~T\%%S\Master.srt" (
                            echo   [+] Syncing Master.srt -> %%~T\%%S\
                            copy "!MASTER_FOUND!" "%%~T\%%S\Master.srt" >nul
                            set /a COPIED_COUNT+=1
                        )
                        if defined MASTER_HI_FOUND (
                            if not exist "%%~T\%%S\Master-HI.srt" (
                                echo   [+] Syncing Master-HI.srt -> %%~T\%%S\
                                copy "!MASTER_HI_FOUND!" "%%~T\%%S\Master-HI.srt" >nul
                                set /a COPIED_COUNT+=1
                            )
                        )
                    )
                )
            )
        )
    )
)

echo.
echo ========================================================
echo Sync Complete! Checked !SHOW_COUNT! show(s), copied !COPIED_COUNT! subtitle file(s).
echo ========================================================
if "%NO_PAUSE%"=="0" pause
exit /b 0
