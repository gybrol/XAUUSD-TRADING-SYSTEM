"""Entry point for a free, read-only online PREVIEW of the web dashboard.

Streamlit Community Cloud runs this file by default. It starts the dashboard in preview
mode: generated prices, no MT5, no broker, every trading command refused. The real bot
runs on Windows with MT5 (see README).
"""

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ["XLS_PREVIEW"] = "1"
runpy.run_path(str(ROOT / "xauusd_bot" / "dashboard" / "web_app.py"), run_name="__main__")
