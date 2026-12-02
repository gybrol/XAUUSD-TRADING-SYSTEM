# Phone and web app (Netlify)

The app lets you watch and control the bot from any browser or your phone: tap **Scan** to see only
high-confidence setups, see them on a chart with indicators and trade markers, and choose **Signals only**,
**Manual** (tap to trade) or **Auto** (the bot places every confident setup).

## How the pieces fit

```
Phone / browser  ──HTTPS──>  Netlify (the app's pages only)
       │
       └──HTTPS──> tunnel (ngrok or Cloudflare) ──> your Windows PC: app server 127.0.0.1:8766
                                                        └─ bot engine ── MetaTrader 5 ── Exness (demo)
```

* **Netlify only hosts the app's pages.** It cannot run the bot: MetaTrader 5 and its Python library only run on
  Windows. The bot keeps running on your PC (later, a Windows VPS), next to MT5.
* The **app server** starts with the bot when `XLS_APP_PASSWORD` is set. It listens only on `127.0.0.1`, so
  nothing on your network can reach it directly.
* A **tunnel** gives it a private HTTPS address the app can call from anywhere. The tunnel program runs on the PC
  too; no router or firewall changes are needed.
* The app works only while the PC is on, MT5 is open, and the bot and the tunnel are running.

## Safety (unchanged by the app)

* This build trades **demo accounts only**. A live account is refused by the bot itself, whatever the app says.
* Any order also needs `enable_auto_trading = true` in the strategy profile **on the PC** (M36.1's
  `InpEnableAutoTrading`). Without it, Manual and Auto show "Orders are blocked" and nothing is sent.
* Every M36.1 check runs before each order: risk per trade, daily loss limit, max trades per day, spread,
  one open position at a time, manual and other-EA exposure.
* **Confidence level** (Settings, default 80/100): Scan lists, Manual offers and Auto trades only READY setups at
  or above it. It can be raised above M36.1's 70, never lowered below it.
* Auto needs you to type `START AUTO TRADING`. **STOP ALL TRADING** works from the app at once and survives
  restarts; resuming needs `RESUME TRADING`.
* The bot never closes or modifies positions (M36.1 has no trade management). Close a position early in your MT5
  app (the MT5 phone app can log in to the same demo account).
* Sign-in: the password is sent once and exchanged for a token that lasts 7 days; the phone never stores the
  password. After 10 wrong passwords in 15 minutes, sign-in is locked for 15 minutes. "Sign out all devices" in
  Settings cancels every token.
* Never put your MT5 login, `XLS_APP_PASSWORD` or tunnel token in the repository or in Netlify. They belong only in
  `xls.env` on the PC (git-ignored).

## Step 1: try it first on a simulation (optional, 5 minutes)

On any PC with Python (no MT5 needed), from the repository folder:

```powershell
pip install -e .
$env:XLS_APP_PASSWORD = "choose-a-long-password"
xauusd-bot app-demo
```

This replays generated prices through the real engine with a simulated broker: a textbook setup appears every
other simulated day, and in Manual mode the simulation pauses up to 90 s for your tap. Nothing is sent to any
broker and the app shows a blue "Simulation" banner. Its results are scripted and say nothing about the strategy.
Then do steps 3 and 4 with it, or run the app locally (`cd webapp`, `npm install`, `npm run dev`) and sign in with
address `http://localhost:8766`.

## Step 2: the bot on your PC with the app server

Follow `docs/NO_VPS.md` part B first (Python, MT5 logged in to the Exness **demo**, `pip install -e .`,
`xauusd-bot check`). Then add to `xls.env` in the bot folder:

```ini
# Phone / web app
XLS_APP_PASSWORD=<at least 12 characters, not used anywhere else>
XLS_APP_PORT=8766
# After step 4, your Netlify address, so only your app can call the bot from a browser:
XLS_APP_ORIGINS=https://<your-site>.netlify.app
```

To let Manual and Auto place **demo** orders, copy the profile and switch the master switch on:

```powershell
copy xauusd_bot\config\profiles\m36_1_parity.toml my_profile.toml
# edit my_profile.toml: enable_auto_trading = true
```

and add `XLS_PARAMETERS_FILE=my_profile.toml` to `xls.env`. The mode itself (Signals only / Manual / Auto) is
then chosen in the app; it starts as `XLS_TRADING_MODE` (default `SIGNAL_ONLY`) until you change it there.

Start the bot as before (`xauusd-bot engine`, or the service from `docs/VPS_SETUP.md`). The log shows
`App server on http://127.0.0.1:8766`.

## Step 3: the tunnel

**ngrok (recommended: the address never changes).**

1. Sign up free at https://ngrok.com and install the Windows agent.
2. In the ngrok dashboard, copy your authtoken and claim your free static domain (Domains, "New Domain").
3. In PowerShell: `ngrok config add-authtoken <your token>` (once), then keep this running:

   ```powershell
   ngrok http --url=<your-domain>.ngrok-free.app 8766
   ```

   Your bot address is `https://<your-domain>.ngrok-free.app`. The app already sends the header that skips
   ngrok's browser warning page.

**Cloudflare quick tunnel (no account, but a new address every time it starts).**

Install `cloudflared` (https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/),
then run `cloudflared tunnel --url http://localhost:8766` and copy the `https://...trycloudflare.com` address it
prints. Type the new address in the app after each restart.

Check: open `https://<your address>/api/health` in a browser. It should show `"status":"ok"`. Every other address
answers "Please sign in again" until you sign in through the app.

### Simplest: one ngrok address, no Netlify

Build the app pages once on the PC (`cd webapp`, `npm ci`, `npm run build`). The app server then serves them
itself at `/`, so your ngrok address is both the app and the bot address:
open `https://<your-domain>.ngrok-free.app` on any phone or browser, sign in, and add it to your home screen.
The address never changes. Skip step 4. (ngrok shows a one-time "You are about to visit" page on the free plan;
tap **Visit Site**.) Rebuild after pulling app updates.

## Step 4: put the app on Netlify (free, optional)

1. Sign in at https://app.netlify.com with GitHub.
2. **Add new site → Import an existing project → GitHub →** `gybrol/XAUUSD-TRADING-SYSTEM`.
3. Branch: the branch of this pull request until it is merged, then `main`. Netlify reads `netlify.toml`
   (base `webapp`, build `npm ci && npm run build`, publish `dist`), so leave the build fields as they are.
4. **Deploy.** You get `https://<random-name>.netlify.app`; rename it under Site configuration if you like.
   Optional: set the environment variable `VITE_DEFAULT_BOT_URL` to your ngrok address so the sign-in page
   fills it in. Pages served from Netlify never show ngrok's "You are about to visit" page, because the app
   reaches the bot with fetch requests that carry the skip header.
5. Put that address in `XLS_APP_ORIGINS` (step 2) and restart the bot.

## Step 5: sign in and install on your phone

1. Open your Netlify address. Enter the bot address from step 3 and your `XLS_APP_PASSWORD`.
2. iPhone: Safari → Share → **Add to Home Screen**. Android: Chrome → ⋮ → **Install app**. It opens full screen
   with its own icon.

## Using it

| Tab | What it does |
|---|---|
| Home | Connection, account, balance, equity, open P/L, today; trading mode; STOP ALL TRADING / resume; open positions |
| Scan | Tap **Scan market**: setups at or above your confidence level, best first, with entry, SL, TP, lots, RR, risk and why it scored what it did. In Manual, **Trade** places the READY one (after a confirmation) and **Skip** drops it. The list then updates live every 3 s. |
| Chart | M1 to H4 candles with the bot's liquidity levels, FVG zone, sweeps, entry / SL / TP, your positions, and entry and exit markers of closed trades; EMA 20/50/200, Bollinger, RSI or MACD calculated from the same candles |
| Trades | 30-day results, closed trades, orders sent, and the bot's activity log |
| Settings | Confidence level, what blocks orders right now, sign out, install help |

How Auto behaves: the bot scans all timeframes every second, as M36.1 does. When a setup becomes READY with
quality at or above your confidence level, it sends a market order with the stop loss and take profit from the
risk preview. Like M36.1, it holds one open position on the symbol at a time, so "all confident setups" means
each one in turn while no bot position is open.

## Troubleshooting

* **"Can't reach your bot"**: the PC is off or asleep, the bot is not running, the tunnel is not running, or the
  address changed (Cloudflare quick tunnel). Check `https://<address>/api/health`.
* **"Wrong password"**: it must match `XLS_APP_PASSWORD` exactly. After 10 tries, wait 15 minutes.
* **Signed out after a week**: tokens last 7 days (`XLS_APP_SESSION_DAYS`). Sign in again.
* **"Orders are blocked right now"**: the list says why: `enable_auto_trading` false in the profile, a non-demo
  account, STOP ALL TRADING on, or MT5's "Allow algorithmic trading" off.
* **Data is old banner**: the engine stopped or MT5 lost its connection. Look at the bot's window or log.
