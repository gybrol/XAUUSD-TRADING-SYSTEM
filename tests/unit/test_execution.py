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
    mk.repo.begin_order(SETUP, "M5", "SELL", 0.12, 101.78, 89.0, "FULL_AUTO", {})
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
    mk.repo.add_command("PAUSE")
    mk.run(ex)
    assert ex.paused and mk.broker.sent == []
    assert lifecycle(mk) == [("EXECUTION_BLOCKED", "Trading is paused from a dashboard")]
    mk.repo.add_command("RESUME")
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
