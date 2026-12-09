@echo off
setlocal enabledelayedexpansion

REM Resolve data-pipeline root (one level above scripts\)
set "ROOT=%~dp0..\"
set "LOG=%~dp0push_data.log"

call :main > "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
type "%LOG%"
echo.
echo Exit code: %RC%
if /i not "%~1"=="auto" pause
exit /b %RC%

:main
REM ================================
REM SETTINGS
REM ================================
set "REPO_URL=https://github.com/sztunter2/tlustes.git"
set "BRANCH=main"
set "TEMP_DIR=%ROOT%_push_repo"
set "KEEP_TEMP=1"

set "FOLDER_PATTERN=data_*"
set "SIGNALS_FILE=signals.csv"
set "ROBO_XF=CON.* PRN.* AUX.* NUL.* COM1.* COM2.* COM3.* COM4.* COM5.* COM6.* COM7.* COM8.* COM9.* LPT1.* LPT2.* LPT3.* LPT4.* LPT5.* LPT6.* LPT7.* LPT8.* LPT9.*"

echo ======================================
echo Preparing clean push to tlustes repository
echo ======================================

REM ================================
REM PREPARE TEMP REPO
REM ================================
if exist "%TEMP_DIR%\.git" (
    echo Using existing temporary repo...
) else (
    if exist "%TEMP_DIR%" rmdir /s /q "%TEMP_DIR%"
    echo Cloning repository...
    git clone "%REPO_URL%" "%TEMP_DIR%"
    if errorlevel 1 ( echo ERROR: Clone failed. & exit /b 1 )
)

cd /d "%TEMP_DIR%"
REM Commit as the GitHub no-reply identity, not the global git identity (that would publish an email)
set "GIT=git -c safe.directory=%TEMP_DIR% -c user.name=sztunter2 -c user.email=168658434+sztunter2@users.noreply.github.com"
%GIT% config core.longpaths true
%GIT% remote set-url origin "%REPO_URL%" >nul 2>nul

echo Fetching latest from origin...
%GIT% fetch origin
%GIT% checkout "%BRANCH%" >nul 2>nul || %GIT% checkout -b "%BRANCH%"

REM ================================
REM CLEAN WHOLE REPO (keep .git)
REM ================================
echo Cleaning repository working tree...
for /f "delims=" %%D in ('dir /b /a:d 2^>nul') do (
    if /i not "%%D"==".git" rmdir /s /q "%%D"
)
for /f "delims=" %%F in ('dir /b /a:-d 2^>nul') do del /f /q "%%F"

REM ================================
REM COPY DATA FROM DATA-PIPELINE ROOT
REM ================================
echo Copying data folders from data-pipeline root...
set "FOUND=0"
for /d %%F in ("%ROOT%%FOLDER_PATTERN%") do (
    set "FOUND=1"
    set "NAME=%%~nxF"
    echo Copying !NAME!...
    robocopy "%%F" "!NAME!" /E /XF %ROBO_XF%
    if !ERRORLEVEL! GEQ 8 ( echo ERROR: Robocopy failed for !NAME!. & exit /b 1 )
)
if "%FOUND%"=="0" (
    echo ERROR: No data_* folders in data-pipeline root. Run find_data.py first.
    exit /b 1
)

if exist "%ROOT%%SIGNALS_FILE%" (
    echo Copying %SIGNALS_FILE%...
    copy /y "%ROOT%%SIGNALS_FILE%" "%SIGNALS_FILE%" >nul
) else (
    echo ERROR: signals.csv not found. Run find_data.py first.
    exit /b 1
)

if exist "%ROOT%docs\DATA_REPO_README.md" (
    echo Copying README.md...
    copy /y "%ROOT%docs\DATA_REPO_README.md" "README.md" >nul
)

if exist "%ROOT%signal_rules.json" (
    echo Copying signal_rules.json...
    copy /y "%ROOT%signal_rules.json" "signal_rules.json" >nul
)

if exist "%ROOT%fundamentals" (
    echo Copying fundamentals folder...
    robocopy "%ROOT%fundamentals" "fundamentals" /E /XF %ROBO_XF% *.tmp >nul
    if !ERRORLEVEL! GEQ 8 ( echo ERROR: Robocopy failed for fundamentals. & exit /b 1 )
)
if exist "%ROOT%fundamentals.csv" (
    echo Copying fundamentals.csv...
    copy /y "%ROOT%fundamentals.csv" "fundamentals.csv" >nul
) else (
    echo WARNING: fundamentals.csv not found - run fetch_fundamentals.py.
)

REM ================================
REM COMMIT AND PUSH
REM ================================
%GIT% add -A

%GIT% rev-parse --verify HEAD >nul 2>nul
if errorlevel 1 (
    %GIT% commit -m "Replace data folders and signals.csv"
) else (
    %GIT% diff-index --quiet HEAD
    if errorlevel 1 (
        %GIT% commit -m "data update %DATE% %TIME%"
        if errorlevel 1 ( echo ERROR: Commit failed. & exit /b 1 )
    ) else (
        echo No changes to commit.
    )
)

echo Pushing to GitHub...
%GIT% push origin "%BRANCH%"
if errorlevel 1 ( echo ERROR: Push failed. & exit /b 1 )

echo ======================================
echo Push completed successfully
echo ======================================

if "%KEEP_TEMP%"=="0" (
    cd /d "%~dp0"
    rmdir /s /q "%TEMP_DIR%"
)

endlocal
exit /b 0
