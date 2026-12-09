"""Run history and failure alerts for the nightly pipeline (called by run_all.bat).

    python run_report.py start                 # a run begins; alerts if the previous one never finished
    python run_report.py finish <rc> [steps]   # a run ends: exit code and the names of the failed steps
    python run_report.py test                  # show a test notification

History: scripts/run_history.log, one line per run (newest at the bottom).
Each night's run_all.log is copied to scripts/logs/ (the last KEEP_LOGS are kept).

A run that failed, or left MANY_FAILURES or more tickers without prices, raises a Windows notification
and writes "TomStocks data update FAILED.txt" on the Desktop (the notification is lost when the PC shuts
down right after the run; the file is not). The next clean run removes the file.
Newly quarantined tickers (ticker_health.py) only raise a notification.
"""
import base64
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import ticker_health

HERE          = Path(__file__).resolve().parent
HISTORY       = HERE / "run_history.log"
RUN_LOG       = HERE / "run_all.log"          # written by the scheduled task's redirect
LOG_DIR       = HERE / "logs"
KEEP_LOGS     = 14
MANY_FAILURES = 50
ALERT_NAME    = "TomStocks data update FAILED.txt"
TS            = "%Y-%m-%d %H:%M"


def desktop():
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and Path(buf.value).is_dir():
            return Path(buf.value)
    except Exception:
        pass
    p = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
    return p if p.is_dir() else None


def toast(title, text):
    """Windows notification; stays in the notification centre. Silently does nothing if it can't be shown."""
    if os.name != "nt":
        return
    esc = lambda s: (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                      .replace('"', "&quot;").replace("'", "&apos;"))
    xml = (f"<toast scenario='reminder'><visual><binding template='ToastGeneric'><text>{esc(title)}</text>"
           f"<text>{esc(text)}</text></binding></visual>"
           "<actions><action content='OK' arguments='dismiss' activationType='system'/></actions></toast>")
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null;"
          "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
          f"$x.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{base64.b64encode(xml.encode()).decode()}')));"
          "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show("
          "[Windows.UI.Notifications.ToastNotification]::new($x))")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                        base64.b64encode(ps.encode("utf-16-le")).decode()],
                       capture_output=True, timeout=30)
    except Exception:
        pass


def history_lines():
    try:
        return [l for l in HISTORY.read_text(encoding="utf-8").splitlines() if l.strip()]
    except OSError:
        return []


def append(status, text=""):
    with HISTORY.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():{TS}}  {status:<11}  {text}".rstrip() + "\n")


def open_start():
    """Start time of a run that has a START line but no result line after it, else None."""
    lines = history_lines()
    if lines and lines[-1][18:].startswith("START"):
        try:
            return datetime.strptime(lines[-1][:16], TS)
        except ValueError:
            return None
    return None


def line_count(path):
    try:
        return sum(1 for l in path.read_text(encoding="utf-8").splitlines() if l.strip())
    except OSError:
        return 0


def keep_run_log(started):
    """Copy of this run's run_all.log (only when the file is being written by this run)."""
    try:
        if not RUN_LOG.exists() or (started and datetime.fromtimestamp(RUN_LOG.stat().st_mtime) < started):
            return
        LOG_DIR.mkdir(exist_ok=True)
        shutil.copyfile(RUN_LOG, LOG_DIR / f"run_all_{datetime.now():%Y-%m-%d_%H%M}.log")
        for old in sorted(LOG_DIR.glob("run_all_*.log"))[:-KEEP_LOGS]:
            old.unlink()
    except OSError:
        pass


def log_problems(limit=15):
    """The lines of run_all.log that say what went wrong."""
    try:
        lines = RUN_LOG.read_text(encoding="utf-8", errors="replace").replace("\r", "\n").splitlines()
    except OSError:
        return []
    hits = [l.strip()[:300] for l in lines
            if any(w in l for w in ("ERROR", "WARNING", "Traceback", "Error:", "Exception")) and "it/s]" not in l]
    return hits[-limit:]


def start():
    prev = open_start()
    if prev:
        msg = f"the run started {prev:{TS}} never finished (stopped, crashed or the PC went off)"
        append("INTERRUPTED", msg)
        toast("TomStocks data: previous run did not finish", msg)
    append("START")


def finish(rc, steps):
    started = open_start()
    minutes = f"{(datetime.now() - started).total_seconds() / 60:.0f} min" if started else ""
    failures = line_count(HERE / "update_failed.log")
    state = ticker_health.load()
    today = datetime.now().date().isoformat()
    in_q = sorted(k for k, e in state.items() if e.get("quarantined"))
    new_q = [k for k in in_q if state[k]["quarantined"] == today]

    status = "FAILED" if rc or steps else "WARN" if failures >= MANY_FAILURES else "OK"
    parts = [minutes]
    if steps:
        parts.append("failed steps: " + ", ".join(steps))
    elif rc:
        parts.append(f"exit code {rc}")
    parts.append(f"tickers without prices: {failures}")
    parts.append(f"in quarantine: {len(in_q)}" + (f" (new: {', '.join(new_q)})" if new_q else ""))
    summary = "; ".join(p for p in parts if p)
    append(status, summary)
    keep_run_log(started)
    print(f"Run report: {status}  {summary}")

    alert = desktop() and desktop() / ALERT_NAME
    if status == "OK":
        if alert and alert.exists():
            alert.unlink()
        if new_q:
            toast("TomStocks data: tickers quarantined",
                  f"No prices from Yahoo, no longer requested: {', '.join(new_q)}")
        return
    toast(f"TomStocks data update {status}", summary)
    if alert:
        body = [f"TomStocks data update {status}  ({datetime.now():{TS}})", "", summary, "",
                "What the log says:", *(log_problems() or ["(nothing marked ERROR or WARNING)"]), "",
                f"Full log:  {RUN_LOG}", f"Older logs: {LOG_DIR}", f"History:   {HISTORY}", "",
                "This file is removed by the next run that finishes without problems."]
        try:
            alert.write_text("\n".join(body), encoding="utf-8")
        except OSError:
            pass


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "start":
        start()
    elif cmd == "finish":
        finish(int(sys.argv[2]) if len(sys.argv) > 2 else 0, sys.argv[3:])
    elif cmd == "test":
        toast("TomStocks data: test", "Notifications from the nightly pipeline look like this.")
        print("Notification sent." if os.name == "nt" else "Notifications work on Windows only.")
    else:
        sys.exit(__doc__)
