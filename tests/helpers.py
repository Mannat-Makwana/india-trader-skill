"""Shared test setup: a temporary trader-india/ folder, no network, the saved
instrument lists, and a way to run each tool the way Claude runs it."""

import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")

os.environ["TRADER_INDIA_NO_NET"] = "1"
os.environ["TRADER_INDIA_NO_NOTIFY"] = "1"
os.environ.pop("TRADER_INDIA_TZ", None)
if "TRADER_INDIA_DIR" not in os.environ or not os.environ["TRADER_INDIA_DIR"].startswith(tempfile.gettempdir()):
    os.environ["TRADER_INDIA_DIR"] = tempfile.mkdtemp(prefix="india-trader-test-")

for d in ("india-core", "india-entry", "india-exit", "india-timemachine", "india-budget", "india-risk",
          "india-broker", "india-alerts", "india-scanner", "india-news", "india-analyst", "india-options"):
    p = os.path.join(ROOT, d)
    if p not in sys.path:
        sys.path.insert(0, p)


def fixture(name):
    return os.path.join(FIX, name)


def fresh_workdir():
    """Empty the workdir and put the saved instrument lists in its cache."""
    wd = os.environ["TRADER_INDIA_DIR"]
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(os.path.join(wd, "cache"))
    for f in ("nse_eq.json", "mcx_fut.json", "nse_fo.json", "mcx_opt.json"):
        shutil.copy(fixture(f), os.path.join(wd, "cache", f))
    return wd


def run(tool, *args):
    """Run india-<tool>/<script> as a CLI. -> (exit code, stdout + stderr)."""
    script = {"entry": "india-entry/entry.py", "exit": "india-exit/exit.py",
              "timemachine": "india-timemachine/timemachine.py", "budget": "india-budget/size.py",
              "risk": "india-risk/check.py", "broker": "india-broker/ticket.py", "alerts": "india-alerts/alerts.py",
              "scanner": "india-scanner/scan.py", "news": "india-news/news.py", "analyst": "india-analyst/facts.py",
              "options": "india-options/opt.py"}[tool]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, os.path.join(ROOT, script)] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=ROOT)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def wpath(*parts):
    return os.path.join(os.environ["TRADER_INDIA_DIR"], *parts)
