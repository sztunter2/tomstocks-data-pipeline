#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "================================================"
echo "  TomStocks data - full historical download"
echo "  Reads tickers/ txt files, saves to all_data/"
echo "================================================"
echo

python3 "$SCRIPT_DIR/download_all.py"

echo
echo "================================================"
echo "  Done."
echo "================================================"
