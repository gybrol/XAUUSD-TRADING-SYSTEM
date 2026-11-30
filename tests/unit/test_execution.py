"""Phase 4 execution: ExecuteSelectedCandidate gates, modes, approvals, idempotency (M36.1 1937-2033)."""

from _trading import MAGIC, M5, Market, account, terminal

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import PositionInfo
from xauusd_bot.execution.modes import TradingMode
from xauusd_bot.execution.orders import ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN, filling_by_symbol

AUTO = M36Parameters(enable_auto_trading=True)
SETUP = "SETUP_PDH_PERIOD_M5_1795582800"


def lifecycle(mk):
    return [(e, m.split(" | ")[-1]) for c, e, m in mk.sc.events if c == "LIFECYCLE"
            and e in ("EXECUTION_BLOCKED", "ORDER_ACCEPTED", "ORDER_REJECTED", "ORDER_OUTCOME_UNKNOWN")]


def test_signal_only_never_sends_and_signals_once():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.SIGNAL_ONLY)
    for _ in range(3):
        mk.run(ex)
    assert mk.broker.sent == []
    signals = [m for _, _, m in mk.sc.events if "READY SIGNAL" in m]
    assert signals == [f"SETUP_ID={SETUP} | READY SIGNAL SELL | M5 | quality 89/100 | entry 97.900 SL 101.780 "
                       "TP 89.000 | lots 0.12 | RR 2.29 | mode SIGNAL_ONLY"]


def test_full_auto_needs_enable_auto_trading():
    mk = Market()  # M36.1 default: InpEnableAutoTrading = false
    ex = mk.executor(TradingMode.FULL_AUTO)
    mk.run(ex)
    assert mk.broker.sent == [] and lifecycle(mk) == []
    assert "InpEnableAutoTrading is false in the strategy profile" in ex.blockers(mk.account, mk.terminal)


def test_full_auto_sends_one_order_like_the_ea():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.FULL_AUTO)
    assert ex.blockers(mk.account, mk.terminal) == []
    mk.run(ex)
    assert len(mk.broker.sent) == 1
    req = mk.broker.sent[0]
    assert (req.is_sell, req.volume, req.stop_loss, req.take_profit) == (True, 0.12, 101.78, 89.0)
    assert (req.magic, req.deviation_points, req.comment, req.filling) == (MAGIC, 30, "XLS M36 M5", ORDER_FILLING_FOK)
    assert lifecycle(mk) == [("ORDER_ACCEPTED", "SELL 0.12 lots; ticket/deal=1001; retcode=10009")]
    assert f"SETUP_ID={SETUP} | AUTOMATIC SELL EXECUTED | M5 | quality 89/100" in [m for _, _, m in mk.sc.events]
    a = mk.strategy.analysis[M5]
    assert not a.candidate_active and a.setup_phase == "ORDER EXECUTED"
    assert mk.strategy.risk[M5].reason == "ORDER EXECUTED" and mk.strategy.selection.ready is None
    assert mk.repo.recent_orders()[0]["status"] == "ACCEPTED"
    mk.run(ex)  # our position is now open
    assert len(mk.broker.sent) == 1


def test_real_account_is_refused_even_without_demo_only_switch():
    for params, reason in ((AUTO, "Demo-account-only safeguard is enabled"),
                           (M36Parameters(enable_auto_trading=True, demo_account_only=False),
                            "Live accounts are refused in this build until demo validation is complete")):
        mk = Market(params=params)
        mk.account = account(demo=False)
        ex = mk.executor(TradingMode.FULL_AUTO)
        mk.run(ex)
        mk.run(ex)
        assert mk.broker.sent == []
        assert lifecycle(mk) == [("EXECUTION_BLOCKED", reason)]  # recorded once, not every cycle


def test_trading_permissions_required():
    for acct, term in ((account(allowed=False), terminal()), (account(), terminal(allowed=False))):
        mk = Market(params=AUTO)
        mk.account, mk.terminal = acct, term
        ex = mk.executor(TradingMode.FULL_AUTO)
        mk.run(ex)
        assert mk.broker.sent == []
        assert lifecycle(mk) == [("EXECUTION_BLOCKED", "Terminal, EA or account trading permission is disabled")]


def test_existing_own_exposure_blocks():
    mk = Market(params=AUTO)
    mk.broker.position_list.append(PositionInfo(1, "XAUUSDm", MAGIC, False, 0.1, 99.0))
    ex = mk.executor(TradingMode.FULL_AUTO)
    mk.run(ex)
    assert mk.broker.sent == []
    assert lifecycle(mk) == [("EXECUTION_BLOCKED", "This EA already has an open position or pending order on symbol")]


def test_broker_rejection_then_30_second_pause():
    mk = Market(params=AUTO)
    mk.broker.fail_with = 10019
    ex = mk.executor(TradingMode.FULL_AUTO)
    mk.run(ex)
    assert lifecycle(mk) == [("ORDER_REJECTED", "paper broker forced rejection")]
    assert mk.strategy.risk[M5].reason == "BROKER REJECTED ORDER: retcode=10019 | paper broker forced rejection"
    assert mk.repo.recent_orders()[0]["status"] == "REJECTED"
    mk.broker.fail_with = None
    mk.now += 29
    mk.run(ex)
    assert len(mk.broker.sent) == 1  # still pausing
    mk.now += 1
    mk.run(ex)
    assert len(mk.broker.sent) == 2 and mk.repo.recent_orders()[0]["status"] == "ACCEPTED"


def test_one_order_per_setup_id():
    mk = Market(params=AUTO)
    oid = mk.repo.begin_order(SETUP, "M5", "SELL", 0.12, 101.78, 89.0, "FULL_AUTO", {})
    mk.repo.finish_order(oid, "ACCEPTED", 10009, 1, 1, 97.9, "done")
    ex = mk.executor(TradingMode.FULL_AUTO)
    mk.run(ex)
    assert mk.broker.sent == []
    assert lifecycle(mk) == [("EXECUTION_BLOCKED", "An order was already sent for this setup ID (idempotency guard)")]


def test_send_exception_keeps_setup_locked():
    mk = Market(params=AUTO)

    def boom(request):
        raise ConnectionError("terminal went away")

    mk.broker.send_market_order = boom
    ex = mk.executor(TradingMode.FULL_AUTO)
    mk.run(ex)
    assert lifecycle(mk) == [("ORDER_OUTCOME_UNKNOWN", "ConnectionError: terminal went away")]
    assert mk.repo.live_order_for_setup(SETUP)["status"] == "SENDING"
    assert mk.strategy.risk[M5].reason == "ORDER OUTCOME UNKNOWN - CHECK TERMINAL"


def test_pause_and_resume_commands():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.FULL_AUTO)
    mk.repo.add_command("PAUSE")  # = STOP ALL TRADING
    mk.run(ex)
    assert ex.paused and mk.broker.sent == []
    assert lifecycle(mk) == [("EXECUTION_BLOCKED", "EMERGENCY STOP is on: all new orders are blocked")]
    mk.repo.add_command("RESUME")  # without the confirmation: refused, still stopped
    mk.run(ex)
    assert ex.paused and mk.broker.sent == []
    mk.repo.add_command("RESUME", payload={"confirm": "RESUME TRADING"})
    mk.run(ex)
    assert not ex.paused and len(mk.broker.sent) == 1


# --- Manual approval -----------------------------------------------------------
def approve(mk, **kw):
    payload = {"volume": 0.12, "stop_loss": 101.78, "take_profit": 89.0} | kw
    return mk.repo.add_command("APPROVE", SETUP, payload)


def test_manual_approval_flow():
    clock = [1000.0]
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.MANUAL_APPROVAL, clock=lambda: clock[0])
    mk.run(ex)
    assert mk.broker.sent == [] and ex.proposal.setup_id == SETUP and ex.proposal.volume == 0.12
    stale = approve(mk, stop_loss=101.0)
    mk.run(ex)
    assert mk.repo.command(stale)["status"] == "STALE" and mk.broker.sent == []
    good = approve(mk)
    mk.run(ex)
    assert mk.repo.command(good)["status"] == "DONE"
    assert len(mk.broker.sent) == 1
    assert f"SETUP_ID={SETUP} | APPROVED SELL EXECUTED | M5 | quality 89/100" in [m for _, _, m in mk.sc.events]


def test_manual_approval_expires():
    clock = [1000.0]
    mk = Market(params=AUTO)
    mk.account = account(allowed=False)  # approval given, but sending is blocked for now
    ex = mk.executor(TradingMode.MANUAL_APPROVAL, clock=lambda: clock[0], approval_timeout_seconds=60)
    mk.run(ex)
    approve(mk)
    mk.run(ex)
    assert ex.proposal.approved_utc == 1000.0 and mk.broker.sent == []
    clock[0] = 1061.0
    mk.account = account()
    mk.run(ex)
    assert mk.broker.sent == [] and ex.proposal.approved_utc is None
    assert any(e == "APPROVAL_EXPIRED" for _, e, _ in mk.sc.events)


def test_rejected_setup_is_not_proposed_again():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.MANUAL_APPROVAL)
    mk.run(ex)
    mk.repo.add_command("REJECT", SETUP)
    mk.run(ex)
    mk.run(ex)
    assert ex.proposal is None and mk.broker.sent == []
    late = approve(mk)
    mk.run(ex)
    assert mk.repo.command(late)["status"] == "STALE"


def test_approval_refused_outside_manual_mode():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.SIGNAL_ONLY)
    cid = approve(mk)
    mk.run(ex)
    assert mk.repo.command(cid)["status"] == "REFUSED"


def test_filling_by_symbol():
    assert filling_by_symbol(1) == ORDER_FILLING_FOK
    assert filling_by_symbol(3) == ORDER_FILLING_FOK
    assert filling_by_symbol(2) == ORDER_FILLING_IOC
    assert filling_by_symbol(0) == ORDER_FILLING_RETURN


def test_trading_mode_parse():
    import pytest

    assert TradingMode.parse(None) is TradingMode.SIGNAL_ONLY
    assert TradingMode.parse("full_auto") is TradingMode.FULL_AUTO
    with pytest.raises(ValueError):
        TradingMode.parse("LIVE")


# --- Re-entry switch (Phase 5) ---------------------------------------------------
def test_reentry_switch_restores_ea_behaviour_after_trade_closed():
    for allow, expected_sends in ((False, 0), (True, 1)):
        mk = Market(params=AUTO)
        mk.repo.finish_order(mk.repo.begin_order(SETUP, "M5", "SELL", 0.12, 101.78, 89.0, "FULL_AUTO", {}),
                             "ACCEPTED", 10009, 1, 1, 97.9, "done")  # first trade, already closed
        ex = mk.executor(TradingMode.FULL_AUTO, allow_setup_reentry=allow)
        mk.run(ex)
        assert len(mk.broker.sent) == expected_sends
        if allow:
            assert [o["attempt"] for o in mk.repo.recent_orders()] == [2, 1]
            assert ex.status(mk.account, mk.terminal)["allow_setup_reentry"] is True


def test_reentry_never_follows_an_unknown_outcome():
    mk = Market(params=AUTO)
    mk.repo.begin_order(SETUP, "M5", "SELL", 0.12, 101.78, 89.0, "FULL_AUTO", {})  # stays SENDING
    ex = mk.executor(TradingMode.FULL_AUTO, allow_setup_reentry=True)
    mk.run(ex)
    assert mk.broker.sent == []
    assert lifecycle(mk) == [("EXECUTION_BLOCKED",
                              "An earlier order for this setup has an unknown outcome - check the terminal")]


def test_schema_2_database_is_migrated(tmp_path):
    import sqlite3

    from xauusd_bot.database.repository import Repository

    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
            server_time INTEGER, setup_id TEXT NOT NULL, timeframe TEXT NOT NULL, side TEXT NOT NULL,
            volume REAL NOT NULL, stop_loss REAL NOT NULL, take_profit REAL NOT NULL, mode TEXT NOT NULL,
            status TEXT NOT NULL, retcode INTEGER, deal INTEGER, order_ticket INTEGER, price REAL, message TEXT,
            request TEXT);
        CREATE UNIQUE INDEX idx_orders_one_live_per_setup ON orders(setup_id) WHERE status IN ('SENDING','ACCEPTED');
        INSERT INTO orders(created_utc, updated_utc, setup_id, timeframe, side, volume, stop_loss, take_profit, mode,
            status) VALUES ('t','t','S1','M5','SELL',0.1,1,1,'FULL_AUTO','ACCEPTED');
    """)
    db.commit()
    db.close()
    repo = Repository(path)
    assert repo.live_orders_for_setup("S1")[0]["attempt"] == 1
    repo.begin_order("S1", "M5", "SELL", 0.1, 1, 1, "FULL_AUTO", {}, attempt=2)
    import pytest

    from xauusd_bot.database.repository import DuplicateOrderError
    with pytest.raises(DuplicateOrderError):
        repo.begin_order("S1", "M5", "SELL", 0.1, 1, 1, "FULL_AUTO", {}, attempt=2)
