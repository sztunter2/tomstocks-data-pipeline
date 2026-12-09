#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=============================="
echo " TomStocks data - full update"
echo "=============================="

echo
echo "[1/6] Downloading / updating price data..."
python3 "$SCRIPT_DIR/update_all.py"

echo
echo "[2/6] Market breadth (market/breadth_*.csv, local only)..."
python3 "$SCRIPT_DIR/market_breadth.py" || echo "WARNING: market_breadth.py failed - keeping previous files."

echo
echo "[3/6] Updating fundamentals..."
python3 "$SCRIPT_DIR/fetch_fundamentals.py" || echo "WARNING: fundamentals update failed - keeping previous file."

echo
echo "[4/6] Saving analyst estimates history..."
python3 "$SCRIPT_DIR/snapshot_estimates.py" || echo "WARNING: snapshot_estimates.py failed."

echo
echo "[5/6] Processing signals and exporting enriched data..."
python3 "$SCRIPT_DIR/find_data.py"

echo
echo "[6/6] Pushing to GitHub..."
bash "$SCRIPT_DIR/push_data.sh"

echo
echo "=============================="
echo " Pipeline finished."
echo "=============================="
