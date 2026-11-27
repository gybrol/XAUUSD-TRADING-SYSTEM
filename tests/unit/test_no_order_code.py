"""S1: Phase 1 must not contain any code path that can place, change or cancel orders."""

import re
from pathlib import Path

import xauusd_bot

PACKAGE = Path(xauusd_bot.__file__).parent
FORBIDDEN = re.compile(
    r"order_send|order_check|TRADE_ACTION_|positions?_close|CTrade|\.Buy\(|\.Sell\(",
)


def test_package_has_no_order_functions():
    hits = []
    for path in PACKAGE.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append(f"{path.relative_to(PACKAGE)}:{n}: {line.strip()}")
    assert hits == [], "Order-related code found in Phase 1:\n" + "\n".join(hits)


def test_snapshot_declares_no_order_code():
    from xauusd_bot.database.repository import Repository
    from xauusd_bot.engine.runner import Engine
    from xauusd_bot.config.trading_parameters import M36Parameters
    from xauusd_bot.market.synthetic import SyntheticProvider

    import tempfile
    from pathlib import Path

    snap = Engine(M36Parameters(), SyntheticProvider(), Repository(":memory:"),
                  data_dir=Path(tempfile.mkdtemp())).cycle()
    assert snap["trading"] == {"order_code_present": False, "mode": "MONITOR ONLY"}
