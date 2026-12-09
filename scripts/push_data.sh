#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$SCRIPT_DIR")"
LOG="$SCRIPT_DIR/push_data.log"
REPO_URL="https://github.com/sztunter2/tlustes.git"
BRANCH="main"
TEMP_DIR="$ROOT/_push_repo"
KEEP_TEMP=1

main() {
    echo "======================================"
    echo "Preparing clean push to tlustes repository"
    echo "======================================"

    # ── Prepare temp repo ──────────────────────────────────────
    if [ -d "$TEMP_DIR/.git" ]; then
        echo "Using existing temporary repo..."
    else
        [ -d "$TEMP_DIR" ] && rm -rf "$TEMP_DIR"
        echo "Cloning repository..."
        git clone "$REPO_URL" "$TEMP_DIR"
    fi

    cd "$TEMP_DIR"
    git -c safe.directory="$TEMP_DIR" remote set-url origin "$REPO_URL" 2>/dev/null || true
    # Commit as the GitHub no-reply identity, not the global git identity (that would publish an email)
    GIT="git -c safe.directory=\"$TEMP_DIR\" -c user.name=sztunter2 -c user.email=168658434+sztunter2@users.noreply.github.com"

    echo "Fetching latest from origin..."
    $GIT fetch origin || echo "WARNING: Fetch failed, continuing with existing state."

    $GIT checkout "$BRANCH" 2>/dev/null || $GIT checkout -b "$BRANCH"

    # ── Clean repo (keep .git) ─────────────────────────────────
    echo "Cleaning repository working tree..."
    find . -maxdepth 1 -mindepth 1 ! -name '.git' -exec rm -rf {} +

    # ── Copy data folders ──────────────────────────────────────
    echo "Copying data folders from data-pipeline root..."
    FOUND=0
    for src in "$ROOT"/data_*/; do
        [ -d "$src" ] || continue
        FOUND=1
        name="$(basename "$src")"
        echo "  Copying $name..."
        cp -r "$src" "$name"
    done

    if [ "$FOUND" -eq 0 ]; then
        echo "ERROR: No data_* folders in data-pipeline root. Run find_data.py first."
        exit 1
    fi

    if [ -f "$ROOT/signals.csv" ]; then
        echo "  Copying signals.csv..."
        cp "$ROOT/signals.csv" signals.csv
    else
        echo "ERROR: signals.csv not found. Run find_data.py first."
        exit 1
    fi

    if [ -f "$ROOT/docs/DATA_REPO_README.md" ]; then
        echo "  Copying README.md..."
        cp "$ROOT/docs/DATA_REPO_README.md" README.md
    fi

    if [ -f "$ROOT/signal_rules.json" ]; then
        echo "  Copying signal_rules.json..."
        cp "$ROOT/signal_rules.json" signal_rules.json
    fi

    if [ -d "$ROOT/fundamentals" ]; then
        echo "  Copying fundamentals folder..."
        cp -r "$ROOT/fundamentals" fundamentals
        find fundamentals -name '*.tmp' -delete
    fi
    if [ -f "$ROOT/fundamentals.csv" ]; then
        echo "  Copying fundamentals.csv..."
        cp "$ROOT/fundamentals.csv" fundamentals.csv
    else
        echo "WARNING: fundamentals.csv not found - run fetch_fundamentals.py."
    fi

    # ── Commit and push ────────────────────────────────────────
    $GIT add -A

    if ! $GIT rev-parse --verify HEAD >/dev/null 2>&1; then
        $GIT commit -m "data update $(date -u '+%Y-%m-%d %H:%M UTC')"
    elif ! $GIT diff-index --quiet HEAD; then
        $GIT commit -m "data update $(date -u '+%Y-%m-%d %H:%M UTC')"
    else
        echo "No changes to commit."
    fi

    echo "Pushing to GitHub..."
    $GIT push origin "$BRANCH"

    echo "======================================"
    echo "Push completed successfully"
    echo "======================================"

    if [ "$KEEP_TEMP" -eq 0 ]; then
        rm -rf "$TEMP_DIR"
    fi
}

main 2>&1 | tee "$LOG"
RC=${PIPESTATUS[0]}
echo
echo "Exit code: $RC"
exit $RC
