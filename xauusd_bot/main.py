"""Command-line entry point.

  xauusd-bot engine [--synthetic [--paper]] [--no-api]   run the engine (and the local API)
  xauusd-bot api                               serve the API from the database only
  xauusd-bot web                               open the Streamlit dashboard
  xauusd-bot desktop                           open the PySide6 dashboard
  xauusd-bot check [--synthetic]               one-shot Phase 1 acceptance check (JSON report)
  xauusd-bot download --from D --to D          copy history from the MT5 terminal to CSV files
  xauusd-bot backtest --from D --to D          replay CSV history through the engine (simulated broker)
  xauusd-bot service                           VPS: run the engine under the supervisor (restart, watchdog, backups)
  xauusd-bot stop                              ask a running service to stop cleanly
  xauusd-bot health [--json]                   is the bot running and connected? exit 0 OK, 1 warning, 2 critical
  xauusd-bot backup                            back up the database now
  xauusd-bot parity --ea-journal F --from --to compare M36.1's Strategy Tester log with the Python replay
  xauusd-bot app-demo [--seconds-per-bar S]    try the phone / web app on a simulation (no MT5, no broker)

The phone / web app (webapp/, on Netlify) talks to the app server that `engine` and `service` start
on 127.0.0.1:8766 when XLS_APP_PASSWORD is set. See docs/WEB_APP.md.

Settings come from environment variables and, for anything not set there, from xls.env
in the working folder (or the file named by XLS_ENV_FILE).
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import PHASE, __version__
from .config.settings import AppSettings
from .config.defect_fixes import load_defect_fixes
from .config.trading_parameters import PARITY_PROFILE, changed_from_defaults, load_parameters
from .core.models import ALL_TIMEFRAMES
from .service.envfile import load_env_file
from .service.instance_lock import AlreadyRunning, InstanceLock
from .service.supervisor import ENGINE_STOP

log = logging.getLogger("xauusd_bot")


def setup_logging(log_dir: Path = Path("logs")) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    rotating = logging.handlers.RotatingFileHandler(
        log_dir / "xauusd_bot.log", maxBytes=10_000_000, backupCount=10, encoding="utf-8"
    )
    rotating.setFormatter(fmt)
    root.handlers[:] = [console, rotating]


def _provider(settings: AppSettings, params, synthetic: bool, paper: bool = False):
    symbol = params.symbol or settings.symbol
    if synthetic:
        from .market.synthetic import SyntheticProvider

        return SyntheticProvider(symbol=symbol, paper_trading=paper)
    from .mt5_connector.provider import MT5Provider

    return MT5Provider(settings, symbol)


def _start_api(settings: AppSettings, repo) -> threading.Thread:
    import uvicorn

    from .api.server import create_app

    config = uvicorn.Config(create_app(repo, settings.api_token), host=settings.api_host, port=settings.api_port, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, name="api", daemon=True)
    t.start()
    log.info("API on http://%s:%s/api/snapshot", settings.api_host, settings.api_port)
    return t


def _start_app_api(settings: AppSettings, repo) -> threading.Thread | None:
    """The phone / web app server (api/app_api.py), only when XLS_APP_PASSWORD is set. Always 127.0.0.1:
    the tunnel (ngrok or Cloudflare) runs on this PC and forwards to it."""
    if not settings.app_password:
        return None
    import uvicorn

    from .api.app_api import WEBAPP_DIST, AppAuth, create_app_server

    auth = AppAuth(settings.app_password, settings.data_dir / "app_secret.key", settings.app_session_days)
    static = settings.app_static_dir or WEBAPP_DIST
    app = create_app_server(repo, auth, list(settings.app_origins) or None, static)
    if (static / "index.html").is_file():
        log.info("App pages served from %s (build them with: cd webapp; npm ci; npm run build)", static)
    config = uvicorn.Config(app, host="127.0.0.1", port=settings.app_port, log_level="warning",
                            proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, name="app-api", daemon=True)
    t.start()
    log.info("App server on http://127.0.0.1:%s (point your tunnel here)", settings.app_port)
    return t


def cmd_app_demo(args: argparse.Namespace) -> int:
    from . import app_demo
    from .database.repository import Repository

    settings = AppSettings.from_env()
    if not settings.app_password:
        log.error("Set XLS_APP_PASSWORD (12+ characters) first: the app signs in with it")
        return 2
    db = settings.data_dir / "app_demo.sqlite3"  # never the real bot's database
    db.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    repo = Repository(db)
    demo = settings.model_copy(update={"db_path": db})
    try:
        _start_app_api(demo, repo)
    except ValueError as exc:
        log.error("%s", exc)
        return 2
    log.info("SIMULATION for the app: generated prices, simulated broker, nothing is sent anywhere. Ctrl+C to stop.")
    stop = threading.Event()
    try:
        app_demo.run(repo, args.seconds_per_bar, stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


def cmd_engine(args: argparse.Namespace) -> int:
    from .database.repository import Repository
    from .engine.runner import Engine
    from .execution.modes import TradingMode

    settings = AppSettings.from_env()
    params = load_parameters(settings.parameters_file)
    mode = TradingMode.parse(settings.trading_mode)
    if args.paper and not args.synthetic:
        log.error("--paper only works with --synthetic")
        return 2
    lock = InstanceLock(settings.data_dir / "engine.lock")
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        log.error("Another engine is already using %s: %s", settings.db_path, exc)
        return 3
    repo = Repository(settings.db_path)
    log.info("Settings: %s", settings.redacted())
    if not args.no_api:
        _start_api(settings, repo)
        try:
            _start_app_api(settings, repo)
        except ValueError as exc:
            log.error("%s", exc)
            lock.release()
            return 2
    fixes = load_defect_fixes(settings.parameters_file)
    if fixes.enabled():
        log.warning("M36.1 defect fixes ON: %s", ", ".join(fixes.enabled()))
    engine = Engine(params, _provider(settings, params, args.synthetic, args.paper), repo,
                    str(settings.parameters_file or PARITY_PROFILE), data_dir=settings.db_path.parent,
                    mode=mode, approval_timeout_seconds=settings.approval_timeout_seconds,
                    allow_setup_reentry=settings.allow_setup_reentry, fixes=fixes, app_controls=True)
    stop = threading.Event()
    threading.Thread(target=_watch_stop_file, args=(settings.data_dir / ENGINE_STOP, stop), name="stop-file",
                     daemon=True).start()
    try:
        engine.run_forever(stop)
    except KeyboardInterrupt:
        stop.set()
    finally:
        lock.release()
    return 0


def _watch_stop_file(path: Path, stop: threading.Event, every: float = 1.0) -> None:
    """The service asks the engine to stop by creating ``engine.stop``; the current cycle finishes first."""
    while not stop.is_set():
        if path.exists():
            log.info("Stop requested by the service")
            stop.set()
            return
        stop.wait(every)


def cmd_api(_: argparse.Namespace) -> int:
    import uvicorn

    from .api.server import create_app
    from .database.repository import Repository

    settings = AppSettings.from_env()
    uvicorn.run(create_app(Repository(settings.db_path), settings.api_token), host=settings.api_host, port=settings.api_port)
    return 0


def cmd_web(_: argparse.Namespace) -> int:
    app = Path(__file__).parent / "dashboard" / "web_app.py"
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app)])


def cmd_desktop(_: argparse.Namespace) -> int:
    from .dashboard.desktop_app import main as desktop_main

    return desktop_main()


def run_check(provider, params, wait_for_tick_seconds: float = 0.0) -> dict[str, Any]:
    """Phase 1 acceptance check (tests I1, I2 and the I4 baseline). Read-only."""
    from .core.clock import format_server
    from .market.candle_validation import validate_series
    from .market.scanner import TimeframeScanner
    from .strategy.liquidity import build_liquidity_map

    report: dict[str, Any] = {
        "version": __version__,
        "phase": PHASE,
        "data_source": provider.source_name,
        "checked_at_utc": datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
        "parameters_changed_from_m36_1": {k: list(v) for k, v in changed_from_defaults(params).items()},
        "checks": {},
    }
    checks = report["checks"]
    connected = provider.connect()
    checks["I1_connect"] = {"pass": connected, "error": "" if connected else provider.last_error()}
    if not connected:
        report["pass"] = False
        return report

    acct = provider.account()
    term = provider.terminal()
    spec = provider.symbol_spec()
    report["terminal"] = term.to_dict() if term else None
    report["account"] = (
        {k: v for k, v in acct.to_dict().items() if k not in ("name",)} if acct else None
    )
    report["symbol_spec"] = spec.to_dict() if spec else None
    checks["I1_demo_account"] = {"pass": bool(acct and acct.is_demo),
                                 "trade_mode": acct.trade_mode_text if acct else None}
    checks["I1_symbol"] = {"pass": spec is not None, "symbol": provider.symbol}

    tick = provider.tick()
    deadline = time.monotonic() + wait_for_tick_seconds
    while tick is None and time.monotonic() < deadline:
        time.sleep(0.5)
        tick = provider.tick()
    if tick and spec:
        report["tick"] = tick.to_dict() | {"time_text": format_server(tick.time),
                                           "spread_points": tick.spread_points(spec.point),
                                           "spread_price": round(tick.ask - tick.bid, spec.digits)}
    checks["I1_tick"] = {"pass": bool(tick and tick.bid > 0 and tick.ask >= tick.bid)}

    scanner = TimeframeScanner(params)
    tf_rows = []
    all_ready = True
    for tf in ALL_TIMEFRAMES:
        series = provider.rates(tf, params.bars_to_load)
        scanner.scan_one(tf, series)
        st = scanner.status[tf]
        val = validate_series(series, tf) if len(series) else None
        all_ready &= st.ready
        tf_rows.append({
            "tf": tf.value, "bars": len(series), "required": scanner.min_bars, "ready": st.ready,
            "last_closed_bar": format_server(st.last_closed_bar),
            "validation_ok": val.ok if val else False,
            "issues": val.issues() if val else ["no data"],
        })
    report["timeframes"] = tf_rows
    checks["I2_nine_timeframes"] = {"pass": all_ready}

    if spec:
        now = tick.time if tick else scanner.status[ALL_TIMEFRAMES[0]].forming_bar
        levels = build_liquidity_map(params, provider.rates, now, spec.point, spec.digits)
        report["liquidity"] = [lv.to_dict() | {"formed_text": format_server(lv.formed)} for lv in levels]
        checks["liquidity_map_built"] = {"pass": len(levels) > 0, "count": len(levels)}

    counts = getattr(provider, "activity_counts", None)
    if callable(counts):
        report["I4_baseline_activity"] = counts()

    report["pass"] = all(c.get("pass") for c in checks.values())
    return report


def cmd_check(args: argparse.Namespace) -> int:
    settings = AppSettings.from_env()
    params = load_parameters(settings.parameters_file)
    provider = _provider(settings, params, args.synthetic)
    try:
        report = run_check(provider, params, wait_for_tick_seconds=5.0)
    finally:
        provider.shutdown()
    text = json.dumps(report, indent=2, default=str)
    print(text)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    return 0 if report.get("pass") else 1


def _date(text: str) -> int:
    """YYYY-MM-DD (or YYYY-MM-DD HH:MM) as server-time seconds."""
    fmt = "%Y-%m-%d %H:%M" if " " in text else "%Y-%m-%d"
    return int(datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp())


def cmd_download(args: argparse.Namespace) -> int:
    from .backtesting.historical_data import csv_path, download_from_mt5, save_csv, save_spec
    from .core.clock import format_server

    settings = AppSettings.from_env()
    params = load_parameters(settings.parameters_file)
    provider = _provider(settings, params, synthetic=False)
    if not provider.connect():
        print(f"MT5 connection failed: {provider.last_error()}")
        return 1
    try:
        spec = provider.symbol_spec()
        data = download_from_mt5(provider.mt5, provider.symbol, _date(args.date_from), _date(args.date_to))
    finally:
        provider.shutdown()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    for tf, bars in data.items():
        save_csv(csv_path(out, provider.symbol, tf), bars)
        first = format_server(bars[0].time)[:16] if bars else "-"
        print(f"{tf.value:>4}: {len(bars):>8} bars from {first}")
    if spec:
        save_spec(out, spec)
    if not data.get(ALL_TIMEFRAMES[0]):
        print("No M1 bars were returned. Raise Tools > Options > Charts > Max bars in chart and try again.")
        return 1
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    from .backtesting.historical_data import load_history, load_spec
    from .backtesting.runner import BacktestConfig

    settings = AppSettings.from_env()
    params = load_parameters(args.parameters or settings.parameters_file)
    symbol = params.symbol or settings.symbol
    data, built = load_history(Path(args.data), symbol)
    m1 = data[ALL_TIMEFRAMES[0]]
    if args.spread_points is None and not any(b.spread for b in m1):
        print("The M1 data has no spread column (all zero). Pass --spread-points.")
        return 2
    cfg = BacktestConfig(symbol=symbol, balance=args.balance, leverage=args.leverage,
                         spread_points=args.spread_points, commission_per_lot=args.commission_per_lot,
                         slippage_points=args.slippage_points, allow_setup_reentry=settings.allow_setup_reentry)
    spec = load_spec(Path(args.data), symbol)
    if spec:
        for f in ("digits", "point", "volume_min", "volume_max", "volume_step"):
            setattr(cfg, f, spec[f])
        cfg.contract_size, cfg.stops_level = spec["trade_contract_size"], spec["trade_stops_level"]
    else:
        print(f"No {symbol}_spec.json beside the data: assuming digits 3, point 0.001, contract 100.")
    start, end = _date(args.date_from), _date(args.date_to)
    out = Path(args.output)

    def progress(done: int, total: int) -> None:
        print(f"  {done:,} / {total:,} minutes", flush=True)

    if built:
        print("Built from M1 (no CSV given): " + ", ".join(built))
    fixes = load_defect_fixes(args.parameters or settings.parameters_file)
    if fixes.enabled():
        print("M36.1 defect fixes ON: " + ", ".join(fixes.enabled()))
    try:
        return _run_backtest_cli(args, params, data, built, cfg, start, end, out, progress, fixes)
    except ValueError as exc:  # period outside the data
        print(f"Backtest not run: {exc}")
        return 2


def _run_backtest_cli(args, params, data, built, cfg, start, end, out, progress, fixes) -> int:
    from .backtesting.report import write_report
    from .backtesting.runner import run_backtest
    from .backtesting.walk_forward import walk_forward

    if args.windows > 1:
        result = walk_forward(params, data, start, end, args.windows, cfg, out, progress, fixes)
        out.mkdir(parents=True, exist_ok=True)
        (out / "walk_forward.json").write_text(json.dumps(result | {"built_from_m1": built}, indent=2),
                                               encoding="utf-8")
        for w in result["windows"]:
            print(f"window {w['window']}: {w['from']} to {w['to']}  trades {w['trades']}  net {w['net']:.2f}  "
                  f"max DD {w['max_equity_drawdown_pct']:.2f} %")
        print(f"{result['profitable_windows']} of {len(result['windows'])} windows profitable. Report: {out}")
        return 0
    r = run_backtest(params, data, start, end, cfg, progress, fixes=fixes)
    s = write_report(r, params.magic_number, out)
    if built:
        s["built_from_m1"] = built
        (out / "summary.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    t = s["trades"]
    print(f"{t['trades']} trades, net {t['net']:.2f}, return {s['account']['return_pct']:+.2f} %, "
          f"max DD {s['account']['max_equity_drawdown_pct']:.2f} %, {s['setups']['fully_confirmed']} confirmed "
          f"setups. Report: {out / 'report.md'}")
    return 0


def _replay_setup(args: argparse.Namespace, settings: AppSettings):
    """Parameters, history and simulated-broker settings shared by `parity` and `live-vs-replay`."""
    from .backtesting.historical_data import load_history, load_spec
    from .backtesting.runner import BacktestConfig

    params = load_parameters(args.parameters or settings.parameters_file)
    symbol = params.symbol or settings.symbol
    data, built = load_history(Path(args.data), symbol)
    cfg = BacktestConfig(symbol=symbol, balance=args.balance, spread_points=args.spread_points,
                         allow_setup_reentry=settings.allow_setup_reentry)
    spec = load_spec(Path(args.data), symbol)
    if spec:
        for f in ("digits", "point", "volume_min", "volume_max", "volume_step"):
            setattr(cfg, f, spec[f])
        cfg.contract_size, cfg.stops_level = spec["trade_contract_size"], spec["trade_stops_level"]
    if cfg.spread_points is None and not any(b.spread for b in data[ALL_TIMEFRAMES[0]]):
        cfg.spread_points = 0
    return params, data, built, cfg


def cmd_live_vs_replay(args: argparse.Namespace) -> int:
    from .database.repository import Repository
    from .parity.compare import compare_logs
    from .parity.live import LIVE_IGNORED, LIVE_LIKELY_CAUSE, LIVE_MISSING_CAUSE, live_inputs, live_log
    from .parity.report import python_log, write_parity_report

    settings = AppSettings.from_env()
    if not settings.db_path.exists():
        print(f"No database at {settings.db_path}: the engine has not run here (check XLS_DB_PATH / xls.env).")
        return 2
    repo = Repository(settings.db_path)
    params, data, built, cfg = _replay_setup(args, settings)
    fixes = load_defect_fixes(args.parameters or settings.parameters_file)
    start, end = _date(args.date_from), _date(args.date_to)
    live = live_log(repo, start, end)
    if not live:
        print("The live database has no strategy log lines in that period (server time). Check --from/--to and "
              "XLS_DB_PATH.")
        return 2
    ignored = set(LIVE_IGNORED)
    for k in args.include or []:
        ignored.discard(k)
    try:
        replay = python_log(params, data, start, end, cfg, trading=False, fixes=fixes)
    except ValueError as exc:
        print(f"Replay not run: {exc}")
        return 2
    res = compare_logs(live, replay, start, end, args.tolerance, frozenset(ignored))
    inputs = live_inputs(repo, args.data, start, end) | {"built_from_m1": built, "defect_fixes_on": fixes.enabled()}
    d = write_parity_report(res, Path(args.output), inputs, left="Live", right="Replay", causes=LIVE_LIKELY_CAUSE,
                            right_only_cause=LIVE_MISSING_CAUSE)
    for row in d["table"]:
        print(f"{row['kind']:<16} live {row['m36_1']:>6}  replay {row['python']:>6}  matched {row['matched']:>6}")
    if res.identical:
        print(f"Identical. Report: {Path(args.output) / 'parity_report.md'}")
        return 0
    f = d["first_difference"]
    print(f"{d['differences_total']} differences; first at {f['m36_1_time'] or f['python_time']}: {f['kind']} "
          f"({f['status']}). Report: {Path(args.output) / 'parity_report.md'}")
    return 1


def cmd_parity(args: argparse.Namespace) -> int:
    from .parity.compare import DEFAULT_IGNORED, KINDS
    from .parity.ea_logs import parse_lifecycle_csv, parse_tester_journal
    from .parity.report import compare_with_python, write_parity_report

    if not args.ea_journal and not args.ea_lifecycle:
        print("Give --ea-journal (Strategy Tester log) and/or --ea-lifecycle (lifecycle CSV).")
        return 2
    ea = []
    for path in args.ea_journal or []:
        ea += parse_tester_journal(path)
    if args.ea_journal and not ea:
        print("No '[XLS M36]' lines with a tester time stamp found in the journal. Was InpPrintEvents true, and "
              "is this the agent log of the test (Tester\\<agent>\\logs\\YYYYMMDD.log)?")
        return 2
    ignored = set(DEFAULT_IGNORED)
    if args.ea_lifecycle:
        lifecycle = parse_lifecycle_csv(args.ea_lifecycle)
        if not args.ea_journal:  # the CSV holds lifecycle events only: compare only those
            ignored = {k for k, _ in KINDS if k != "lifecycle"} | {"other"}
            ea = lifecycle
    for k in args.include or []:
        ignored.discard(k)

    settings = AppSettings.from_env()
    params, data, built, cfg = _replay_setup(args, settings)
    start, end = _date(args.date_from), _date(args.date_to)
    try:
        res = compare_with_python(ea, params, data, start, end, cfg, args.tolerance, frozenset(ignored),
                                  trading=args.trading, fixes=load_defect_fixes(args.parameters or
                                                                                settings.parameters_file))
    except ValueError as exc:
        print(f"Parity check not run: {exc}")
        return 2
    d = write_parity_report(res, Path(args.output), {
        "ea_journal": args.ea_journal, "ea_lifecycle": args.ea_lifecycle, "data": args.data,
        "built_from_m1": built, "python_trading": args.trading,
        "defect_fixes_on": load_defect_fixes(args.parameters or settings.parameters_file).enabled()})
    for row in d["table"]:
        print(f"{row['kind']:<16} M36.1 {row['m36_1']:>6}  Python {row['python']:>6}  matched {row['matched']:>6}")
    if res.identical:
        print(f"Identical. Report: {Path(args.output) / 'parity_report.md'}")
        return 0
    f = d["first_difference"]
    print(f"{d['differences_total']} differences; first at {f['m36_1_time'] or f['python_time']}: {f['kind']} "
          f"({f['status']}). Report: {Path(args.output) / 'parity_report.md'}")
    return 1


def cmd_service(args: argparse.Namespace) -> int:
    from .database.repository import Repository
    from .service.notify import AlertNotifier, telegram_sender
    from .service.supervisor import Supervisor, spawn_engine

    settings = AppSettings.from_env()
    lock = InstanceLock(settings.data_dir / "service.lock")
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        log.error("The service is already running: %s", exc)
        return 3
    repo = Repository(settings.db_path)
    notifier = None
    if settings.telegram_bot_token and settings.telegram_chat_id:
        notifier = AlertNotifier(repo, telegram_sender(settings.telegram_bot_token, settings.telegram_chat_id),
                                 settings.telegram_severities)
        log.info("Telegram alerts on (%s)", ", ".join(settings.telegram_severities))
    extra = (["--no-api"] if args.no_api else []) + (["--synthetic"] if args.synthetic else []) + \
        (["--paper"] if args.paper else [])
    try:
        return Supervisor(settings, repo, lambda: spawn_engine(extra), notifier=notifier).run()
    finally:
        lock.release()


def cmd_stop(args: argparse.Namespace) -> int:
    from .service.supervisor import read_status, request_stop

    settings = AppSettings.from_env()
    path = request_stop(settings.data_dir)
    print(f"Stop requested ({path}).")
    if not args.wait:
        return 0
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        status = read_status(settings.data_dir)
        if not path.exists() and (status is None or not status.get("running")):
            print("Service stopped.")
            return 0
        time.sleep(1)
    print("The service has not confirmed the stop yet. Is it running? See `xauusd-bot health`.")
    return 1


def cmd_health(args: argparse.Namespace) -> int:
    from .database.repository import Repository
    from .service.health import as_json, as_text, exit_code, health_report
    from .service.supervisor import read_status

    settings = AppSettings.from_env()
    if not settings.db_path.exists():
        print(f"No database at {settings.db_path}: the engine has not run here (check XLS_DB_PATH / xls.env).")
        return 2
    report = health_report(settings, Repository(settings.db_path))
    report["service"] = read_status(settings.data_dir)
    if args.json:
        print(as_json(report))
    else:
        print(as_text(report))
        svc = report["service"]
        if svc:
            print(f"  service  running={svc.get('running')} heartbeat {svc.get('heartbeat_utc')} restarts "
                  f"{svc.get('restarts')} last backup {svc.get('last_backup_utc')}")
        else:
            print("  service  no status file (not running as a service)")
    return exit_code(report)


def cmd_stop_trading(args: argparse.Namespace) -> int:
    """Emergency STOP ALL TRADING straight in the database: needs neither the engine nor the API."""
    from .database.repository import Repository
    from .execution.stop_control import stop_all_trading, stop_info

    settings = AppSettings.from_env()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    repo = Repository(settings.db_path)
    newly = stop_all_trading(repo, "command line", args.reason or "")
    info = stop_info(repo) or {}
    print(("STOP ALL TRADING is now ON" if newly else "STOP ALL TRADING was already ON")
          + f" (since {info.get('since_utc')}, from {info.get('source')}). The engine sends no new order "
          "from its next cycle; open positions keep their stop loss and take profit.")
    return 0


def cmd_resume_trading(args: argparse.Namespace) -> int:
    from .database.repository import Repository
    from .execution.stop_control import RESUME_CONFIRMATION, is_stopped, resume_trading

    settings = AppSettings.from_env()
    if not settings.db_path.exists():
        print(f"No database at {settings.db_path}.")
        return 2
    repo = Repository(settings.db_path)
    if not is_stopped(repo):
        print("Trading is not stopped.")
        return 0
    ok, message = resume_trading(repo, "command line", RESUME_CONFIRMATION if args.confirm else None)
    print(message if ok else "Still stopped. Add --confirm to resume trading.")
    return 0 if ok else 1


def cmd_demo_report(args: argparse.Namespace) -> int:
    from .audit.demo_validation import demo_report, write_demo_report
    from .database.repository import Repository

    settings = AppSettings.from_env()
    if not settings.db_path.exists():
        print(f"No database at {settings.db_path}: the engine has not run here (check XLS_DB_PATH / xls.env).")
        return 2
    since = None
    if args.since:
        since = datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    report = demo_report(Repository(settings.db_path), since)
    path = write_demo_report(report, Path(args.output))
    o = report["orders"]
    print(f"Demo validation report: {path}")
    print(f"  account {report['account']['type'] or '-'}, orders {o['sent']} {o['by_status'] or ''}, "
          f"unknown outcome {len(o['unknown_outcome'])}")
    print("  The report collects evidence only; it does not decide readiness for live trading.")
    return 0


def cmd_backup(_: argparse.Namespace) -> int:
    from .service.backup import backup_database

    settings = AppSettings.from_env()
    if not settings.db_path.exists():
        print(f"No database at {settings.db_path}.")
        return 2
    print(f"Backed up to {backup_database(settings.db_path, settings.backup_dir, settings.backup_keep_days)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="xauusd-bot", description=f"XAUUSD bot {__version__} - {PHASE}")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("engine", help="run the engine and local API")
    p.add_argument("--synthetic", action="store_true", help="use generated data instead of MT5")
    p.add_argument("--paper", action="store_true",
                   help="with --synthetic: report a demo account with trading permitted and fill orders in memory")
    p.add_argument("--no-api", action="store_true", help="do not start the API in this process")
    p.set_defaults(func=cmd_engine)
    sub.add_parser("api", help="serve the API from the database").set_defaults(func=cmd_api)
    sub.add_parser("web", help="open the web dashboard").set_defaults(func=cmd_web)
    sub.add_parser("desktop", help="open the desktop dashboard").set_defaults(func=cmd_desktop)
    p = sub.add_parser("check", help="one-shot Phase 1 acceptance check")
    p.add_argument("--synthetic", action="store_true")
    p.add_argument("--output", help="also write the JSON report to this file")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("download", help="copy history from the MT5 terminal to CSV files")
    p.add_argument("--from", dest="date_from", required=True, help="YYYY-MM-DD, server time")
    p.add_argument("--to", dest="date_to", required=True, help="YYYY-MM-DD, server time")
    p.add_argument("--output", default="data/history")
    p.set_defaults(func=cmd_download)
    p = sub.add_parser("backtest", help="replay history through the engine on a simulated broker")
    p.add_argument("--data", default="data/history", help="folder with <SYMBOL>_<TF>.csv files (M1 required)")
    p.add_argument("--from", dest="date_from", required=True, help="YYYY-MM-DD, server time")
    p.add_argument("--to", dest="date_to", required=True, help="YYYY-MM-DD, server time")
    p.add_argument("--spread-points", type=int, default=None,
                   help="fixed spread; default is each M1 bar's recorded spread")
    p.add_argument("--commission-per-lot", type=float, default=0.0, help="per lot, per side, account currency")
    p.add_argument("--slippage-points", type=int, default=0, help="against you on every fill")
    p.add_argument("--balance", type=float, default=10_000.0)
    p.add_argument("--leverage", type=int, default=200)
    p.add_argument("--windows", type=int, default=1, help="walk-forward: split the period into N windows")
    p.add_argument("--parameters", help="parameter profile JSON (default: M36.1 parity)")
    p.add_argument("--output", default="reports/backtest")
    p.set_defaults(func=cmd_backtest)
    p = sub.add_parser("service", help="VPS: keep the engine running (restart, watchdog, backups, alerts)")
    p.add_argument("--no-api", action="store_true", help="do not start the local API in the engine")
    p.add_argument("--synthetic", action="store_true", help="trial run on generated data (no MT5)")
    p.add_argument("--paper", action="store_true", help="with --synthetic: fill orders in memory")
    p.set_defaults(func=cmd_service)
    p = sub.add_parser("stop", help="ask the running service to stop cleanly")
    p.add_argument("--wait", type=int, default=0, help="seconds to wait for the service to confirm")
    p.set_defaults(func=cmd_stop)
    p = sub.add_parser("health", help="health check; exit 0 OK, 1 warning, 2 critical")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_health)
    sub.add_parser("backup", help="back up the database now").set_defaults(func=cmd_backup)
    p = sub.add_parser("demo-report", help="evidence from the demo run: orders, slippage, errors, results")
    p.add_argument("--since", help="YYYY-MM-DD (UTC); default: everything recorded")
    p.add_argument("--output", default="reports/demo")
    p.set_defaults(func=cmd_demo_report)
    p = sub.add_parser("stop-trading", help="EMERGENCY: block every new order now (works without engine or API)")
    p.add_argument("--reason", default="", help="kept with the stop and shown in the dashboards")
    p.set_defaults(func=cmd_stop_trading)
    p = sub.add_parser("resume-trading", help="lift the emergency stop (needs --confirm)")
    p.add_argument("--confirm", action="store_true", help="yes, resume trading")
    p.set_defaults(func=cmd_resume_trading)
    p = sub.add_parser("parity", help="compare M36.1's Strategy Tester log with the Python replay")
    p.add_argument("--ea-journal", action="append", help="Strategy Tester agent log (repeat for several days)")
    p.add_argument("--ea-lifecycle", help="XLS_M36_<symbol>_lifecycle.csv from the tester's Common Files")
    p.add_argument("--data", default="data/history", help="the same history, from `xauusd-bot download`")
    p.add_argument("--from", dest="date_from", required=True, help="the tester's start date (server time)")
    p.add_argument("--to", dest="date_to", required=True, help="the tester's end date (server time)")
    p.add_argument("--tolerance", type=int, default=90, help="seconds between matching events (default 90)")
    p.add_argument("--include", action="append", choices=["risk_preview", "new_bar"],
                   help="also compare these kinds (not compared by default)")
    p.add_argument("--trading", action="store_true",
                   help="replay with orders on (only if the tester run had InpEnableAutoTrading=true)")
    p.add_argument("--spread-points", type=int, default=None)
    p.add_argument("--balance", type=float, default=10_000.0, help="the tester's initial deposit")
    p.add_argument("--parameters", help="the same inputs as the tester run (default: M36.1 parity)")
    p.add_argument("--output", default="reports/parity")
    p.set_defaults(func=cmd_parity)
    p = sub.add_parser("app-demo", help="try the phone / web app on a simulation (no MT5, nothing is sent)")
    p.add_argument("--seconds-per-bar", type=float, default=0.5,
                   help="real seconds per simulated M1 bar (default 0.5: two minutes of market per second)")
    p.set_defaults(func=cmd_app_demo)
    p = sub.add_parser("live-vs-replay", help="compare the live (demo) engine's log with a replay of the same period")
    p.add_argument("--data", default="data/history", help="history downloaded after the period, `xauusd-bot download`")
    p.add_argument("--from", dest="date_from", required=True, help="start date (server time), YYYY-MM-DD")
    p.add_argument("--to", dest="date_to", required=True, help="end date (server time), YYYY-MM-DD")
    p.add_argument("--tolerance", type=int, default=90, help="seconds between matching events (default 90)")
    p.add_argument("--include", action="append", choices=["risk_preview", "new_bar", "lifecycle", "order"],
                   help="also compare these kinds (not compared by default)")
    p.add_argument("--spread-points", type=int, default=None)
    p.add_argument("--balance", type=float, default=10_000.0)
    p.add_argument("--parameters", help="the profile the live engine used (default: XLS_PARAMETERS_FILE)")
    p.add_argument("--output", default="reports/live_vs_replay")
    p.set_defaults(func=cmd_live_vs_replay)
    args = parser.parse_args(argv)
    applied = load_env_file()
    setup_logging()
    if applied:
        log.info("Settings file: %s", ", ".join(applied))
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
