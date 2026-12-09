@echo off
cd /d "%~dp0"

REM "run_all.bat auto"          = unattended run (Task Scheduler): no pauses
REM "run_all.bat auto shutdown" = same + shutdown at the end
set "AUTO=0"
if /i "%~1"=="auto" set "AUTO=1"
if "%AUTO%"=="1" set "PYTHONIOENCODING=utf-8"
set "RC=0"
REM names of the steps that failed, for the run report (run_history.log, notification)
set "FAILED="

echo ==============================
echo  TomStocks data - full update
echo  %DATE% %TIME%
echo ==============================
python "%~dp0run_report.py" start

echo.
echo [1/8] Updating daily price data (1d)...
python "%~dp0update_all.py"
if errorlevel 1 ( echo ERROR: update_all.py failed. & set "RC=1" & set "FAILED=%FAILED% prices" & goto :finish )

echo.
echo [2/8] Updating full-history weekly data (1w)...
python "%~dp0download_interval.py" 1w
if errorlevel 1 ( echo WARNING: weekly download failed - 1w falls back to daily resample. & set "RC=1" & set "FAILED=%FAILED% weekly" )

echo.
echo [3/8] Updating full-history monthly data (1M)...
python "%~dp0download_interval.py" 1M
if errorlevel 1 ( echo WARNING: monthly download failed - 1M falls back to daily resample. & set "RC=1" & set "FAILED=%FAILED% monthly" )

echo.
echo [4/8] Market breadth (market\breadth_*.csv, local only)...
python "%~dp0market_breadth.py"
if errorlevel 1 ( echo WARNING: market_breadth.py failed - previous breadth files are kept. & set "RC=1" & set "FAILED=%FAILED% breadth" )

echo.
echo [5/8] Updating fundamentals (max 8 min; oldest first, the rest next run).
python "%~dp0fetch_fundamentals.py"
if errorlevel 1 ( echo WARNING: fundamentals update failed - previous fundamentals.csv is kept. & set "RC=1" & set "FAILED=%FAILED% fundamentals" )

echo.
echo [6/8] Saving analyst estimates history (fundamentals_history\estimates.csv, local only)...
python "%~dp0snapshot_estimates.py"
if errorlevel 1 ( echo WARNING: snapshot_estimates.py failed. & set "RC=1" & set "FAILED=%FAILED% estimates" )

echo.
echo [7/8] Processing signals and exporting enriched data...
python "%~dp0find_data.py"
if errorlevel 1 ( echo ERROR: find_data.py failed. & set "RC=1" & set "FAILED=%FAILED% signals" & goto :finish )

echo.
echo [8/8] Pushing to GitHub...
call "%~dp0push_data.bat" %1
if errorlevel 1 ( set "RC=1" & set "FAILED=%FAILED% push" )

echo.
echo ==============================
echo  Pipeline finished.
echo ==============================

:finish
echo Exit code: %RC%  (%DATE% %TIME%)
python "%~dp0run_report.py" finish %RC% %FAILED%
if /i "%~2"=="shutdown" shutdown /s /t 300 /c "TomStocks data: aktualizacja zakonczona, wylaczenie za 5 min. Anuluj: shutdown /a"
if "%AUTO%"=="0" pause
exit /b %RC%
