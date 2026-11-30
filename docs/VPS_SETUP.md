# Running the bot on a Windows VPS

This guide sets up the bot so that it runs unattended, restarts itself, survives reboots and
tells you when something is wrong. The defaults stay safe: **SIGNAL_ONLY mode, demo accounts
only**. Nothing in this setup turns trading on.

## 1. The VPS

* Windows Server 2019/2022 or Windows 10/11, 2 vCPU, 4 GB RAM and 40 GB disk are plenty.
* A location close to the Exness MT5 servers keeps latency low (Exness lists its server
  locations in the Personal Area).
* Set the VPS time zone however you like: the bot uses the broker's server time from MT5.
* Turn off sleep and hibernation. Allow Windows Update to restart only outside the hours
  you trade (*Settings > Windows Update > Advanced > Active hours*).

## 2. Install MT5 and Python

1. Install the **Exness MetaTrader 5** terminal and log in to your **demo** account.
   Tick *Save password* so the terminal logs in again after a restart.
2. In MT5, *Tools > Options > Charts > Max bars in chart*: set at least 100000 (or
   Unlimited) so history downloads and the H4/D1 levels have enough bars.
3. Install **Python 3.12 (64-bit)** from python.org with *Add python.exe to PATH* and the
   *py launcher* ticked.
4. Install **Git for Windows**, or download the repository as a ZIP.

## 3. Install the bot

```powershell
git clone https://github.com/gybrol/XAUUSD-TRADING-SYSTEM.git C:\xauusd-bot
cd C:\xauusd-bot
powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
notepad xls.env
```

`install.ps1` creates `.venv`, installs the bot and both dashboards, creates `data\` and
`logs\`, and creates `xls.env` from `xls.env.example`. `xls.env` can hold your MT5 password,
so the script limits it to your Windows account, SYSTEM and Administrators. It is git-ignored.

In `xls.env`, set at least `XLS_MT5_PATH` (the terminal you just installed). Leave the
login, password and server empty to use the account that is logged in to the terminal.

Then check the connection (this sends nothing):

```powershell
.venv\Scripts\xauusd-bot.exe check
```

It must end with `"pass": true` and show `trade_mode_text: DEMO`.

## 4. Start automatically

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows\register_tasks.ps1 -WithWebDashboard -StartNow
```

This creates Task Scheduler tasks under **\XAUUSD Bot\\**:

| Task | Runs | When |
|---|---|---|
| Engine service | `xauusd-bot service` | at logon of your account (30 s delay); restarted every minute by Task Scheduler if it ends with an error |
| Web dashboard (with `-WithWebDashboard`) | `xauusd-bot web`, headless, http://localhost:8501 | at logon |

**Why at logon and not as a Windows service?** The MT5 terminal is a desktop program. Windows
services run in session 0, without a desktop, where the terminal does not run reliably. So
the bot runs in your user session.

**Surviving reboots: automatic logon.** For the task to start after a reboot, Windows must
log your account in by itself. Use Microsoft's *Sysinternals Autologon*
(https://learn.microsoft.com/sysinternals/downloads/autologon), which stores the password
encrypted. Then lock the session instead of signing out when you leave an RDP connection:
closing the RDP window keeps the session (and the bot) running; *Sign out* stops it.

## 5. What the service does

`xauusd-bot service` is a small supervisor around the engine:

* **Restarts** the engine if it exits, after 5 s, then 10, 20 ... up to 5 minutes. The pause
  returns to 5 s after the engine has run for 10 minutes.
* **Watchdog**: if the engine is running but has not written a snapshot for
  `XLS_WATCHDOG_SECONDS` (default 120), it is treated as hung and restarted.
* **One engine only**: a second engine (or a second service) on the same database refuses to
  start, so two copies can never send two orders for the same setup.
* **Clean stop**: `deploy\windows\stop.ps1` (or `xauusd-bot stop --wait 60`) asks the engine
  to finish its current cycle and exit.
* **Backups**: copies the database to `data\backups\` every `XLS_BACKUP_EVERY_HOURS` (24) and
  deletes copies older than `XLS_BACKUP_KEEP_DAYS` (14); the newest is always kept.
  `xauusd-bot backup` makes one immediately.
* **Status**: writes `data\service_status.json` (heartbeat, engine process, restarts, last
  backup) and logs `SERVICE` events, which also appear as dashboard alerts.

MT5 disconnections are handled by the engine itself: it retries the connection (pause
growing from 2 s to 60 s) and logs `DISCONNECTED` / `CONNECTED` events. If the terminal was
closed, the retry calls `mt5.initialize(path=XLS_MT5_PATH)`, which according to the
MetaTrader5 package documentation starts the terminal again. This has not been verified on
your VPS yet; it is part of the acceptance checks below.

An order whose outcome is unknown (for example the VPS lost power during the send) is
recorded before it is sent and blocks every further attempt for that setup until you check
it in MT5. A restart therefore never sends a duplicate order.

## 6. Daily use

```powershell
deploy\windows\status.ps1     # tasks + health check (exit 0 OK, 1 warning, 2 critical)
deploy\windows\stop.ps1       # before maintenance, updates or upgrades
deploy\windows\start.ps1      # start again without logging off and on
deploy\windows\stop_trading.ps1   # EMERGENCY: block every new order now (engine keeps running)
deploy\windows\resume_trading.ps1 # lift the emergency stop (asks you to type RESUME TRADING)
```

`stop.ps1` stops the bot's processes; `stop_trading.ps1` keeps them running (dashboards, alerts, logging) but
blocks every new order until you resume. Neither closes open positions.

`xauusd-bot health` checks: snapshot age (engine alive), MT5 connection, account type,
trading mode, emergency stop, daily guard, recent engine errors, last backup and free disk space.

Logs: `logs\xauusd_bot.log` (rotated at 10 MB, 10 files kept).

## 7. Alerts on your phone (optional)

1. In Telegram, talk to **@BotFather**, send `/newbot` and copy the token.
2. Send any message to your new bot, then open
   `https://api.telegram.org/bot<token>/getUpdates` and copy `chat.id`.
3. Put both in `xls.env`:
   ```
   XLS_TELEGRAM_BOT_TOKEN=123456:ABC...
   XLS_TELEGRAM_CHAT_ID=987654321
   ```
4. Restart the service (`stop.ps1`, then `start.ps1`).

By default you get CRITICAL (disconnected, engine error, engine restarted, order outcome
unknown, daily guard), ACTION (approval needed, READY setup), WARNING and SUCCESS (order
accepted) alerts. Change `XLS_TELEGRAM_SEVERITIES` to send fewer. At most 15 messages a
minute are sent; anything above that arrives as one summary. Old events are never replayed.

## 8. Looking at the dashboards from your own PC

The API listens on 127.0.0.1 only. Choose one:

* **RDP** into the VPS and use the dashboards there (simplest).
* **SSH tunnel**: enable the OpenSSH Server feature on the VPS, then on your PC:
  ```powershell
  ssh -N -L 8765:127.0.0.1:8765 -L 8501:127.0.0.1:8501 you@your-vps
  ```
  Open http://localhost:8501, or run `xauusd-bot desktop` on your PC (it talks to
  http://127.0.0.1:8765, which the tunnel forwards).

Do not open port 8765 or 8501 in the VPS firewall. If you use approvals remotely, also set
`XLS_API_TOKEN` (the same value on the VPS and on your PC).

## 9. Updating the bot

```powershell
cd C:\xauusd-bot
deploy\windows\stop.ps1
git pull
deploy\windows\install.ps1
deploy\windows\start.ps1
```

The database schema migrates by itself. `xls.env` is never overwritten.

## 10. Acceptance checks on the VPS (please run and send me the output)

| # | Do | Expected |
|---|---|---|
| V1 | `install.ps1`, then `xauusd-bot check` | `"pass": true`, DEMO account |
| V2 | `register_tasks.ps1 -StartNow`, wait 1 min, `status.ps1` | task Running, health OK (backup line may warn until the first backup) |
| V3 | In Task Manager, end the `python.exe` running `xauusd_bot engine` | `status.ps1` shows restarts 1 and the engine back within ~10 s |
| V4 | Close the MT5 terminal | `DISCONNECTED` alert, then the terminal reopens and `CONNECTED` follows |
| V5 | Restart the VPS (with Autologon on) | the bot is running again ~1 min after logon, without RDP |
| V6 | `stop.ps1` | "Service stopped."; no `python.exe` of the bot left |
| V7 | Telegram configured, then V3 again | a CRITICAL message arrives on your phone |

## 11. Removing it

`deploy\windows\uninstall.ps1` stops the bot and removes the scheduled tasks. It keeps
`data\` (database and backups), `logs\` and `xls.env`. Add `-RemoveVenv` to delete `.venv`.
