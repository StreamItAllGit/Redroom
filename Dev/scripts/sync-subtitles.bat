@echo off
setlocal enabledelayedexpansion

:: Redroom - Subtitle Sync Utility (Non-pausing Standard 12 operational script)
:: Propagates Master, Forced, Translation, Commentary, Regular, Extra, Auto, and JPN subtitles to video sidecars.

set "DRIVES=H F E D G V W X Z"

for %%D in (%DRIVES%) do (
    if exist "%%D:\Media\" (
        echo ======================================================
        echo Processing Drive %%D:\Media\
        echo ======================================================

        for /R "%%D:\Media\" %%G IN (*.mkv) do (
            REM Skip unmerged multi-part keep_ptx MKVs (pt1, pt2, ...) so generic Master.srt never overwrites part-specific sidecars
            echo %%~nG| findstr /R /I " pt[1-9][0-9]*$" >nul || (
                if exist "%%~dpGMaster.srt" (
                    xcopy "%%~dpGMaster.srt" "%%~dpG%%~nG.en.sdh.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGForced.srt" (
                    xcopy "%%~dpGForced.srt" "%%~dpG%%~nG.en.forced.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGTranslation.srt" (
                    xcopy "%%~dpGTranslation.srt" "%%~dpG%%~nG.en.translation.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGCommentary.srt" (
                    xcopy "%%~dpGCommentary.srt" "%%~dpG%%~nG.en.commentary.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGRegular.srt" (
                    xcopy "%%~dpGRegular.srt" "%%~dpG%%~nG.en.regular.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGExtra.srt" (
                    xcopy "%%~dpGExtra.srt" "%%~dpG%%~nG.en.extra.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGAuto.srt" (
                    xcopy "%%~dpGAuto.srt" "%%~dpG%%~nG.en.auto.srt*" /c /f /y /b /d >nul 2>&1
                )
                if exist "%%~dpGJPN.srt" (
                    xcopy "%%~dpGJPN.srt" "%%~dpG%%~nG.jp.srt*" /c /f /y /b /d >nul 2>&1
                )
            )
        )
    )
)

echo Subtitle synchronization complete.
exit /b 0
