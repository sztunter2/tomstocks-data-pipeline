@echo off
cd /d "%~dp0"

echo ================================================
echo   TomStocks data - full historical download
echo   Reads tickers\ txt files, saves to all_data\
echo ================================================
echo.

python "%~dp0download_all.py"

echo.
echo ================================================
echo   Done.
echo ================================================
pause
