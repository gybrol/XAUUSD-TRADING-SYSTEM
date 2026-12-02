# Without a VPS

There are two ways to see the bot before you have a VPS.

* **A. Free online preview:** look at the dashboard from any browser or phone. Generated prices, read-only, it cannot trade.
* **B. The real bot on your own Windows PC:** MT5 and your Exness **demo** account. It runs only while the PC is on.

## A. Free online preview (Streamlit Community Cloud)

This runs the web dashboard with the engine inside it, on **generated prices**. There is no MT5, no broker
and no account. Every trading button is removed or refused, and the page says so at the top. Use it to see the
dashboard and how the strategy reads a market. Its prices are not XAUUSD prices.

You need a free Streamlit account linked to your GitHub. It takes about 5 minutes:

1. Go to https://share.streamlit.io and choose **Continue with GitHub**. Sign in as the owner of
   `gybrol/XAUUSD-TRADING-SYSTEM`.
2. The repository is private, so allow Streamlit to see private repositories when GitHub asks.
3. Click **Create app**, then **Deploy a public app from GitHub** (the wording may differ slightly), and fill in:
   * Repository: `gybrol/XAUUSD-TRADING-SYSTEM`
   * Branch: `phase-15-free-preview` (switch it to `main` once every PR is merged)
   * Main file path: `streamlit_app.py`
   * App URL: any free name you like, for example `xauusd-bot-preview`
4. Click **Deploy**. The first start takes a few minutes while it installs `requirements.txt`. You then get
   a link like `https://xauusd-bot-preview.streamlit.app`.

An app from a private repository is private: only people you invite in the app's **Share** settings can open
it. Free apps go to sleep after a few days without visitors; opening the link wakes them up in about a minute.

The preview uses only `streamlit_app.py`, `requirements.txt` and the `xauusd_bot` package. It does not
need `xls.env` or any password, so never put your MT5 login into Streamlit's secrets.

## B. The real bot on your Windows PC (demo account)

This is the same bot a VPS would run, on your own PC. It stays **demo-only**, and in its default
**SIGNAL_ONLY** mode it only shows signals. It stops when the PC sleeps or shuts down.

1. Install:
   * Python 3.12 from https://www.python.org/downloads/. Tick "Add python.exe to PATH".
   * Git from https://git-scm.com/download/win.
   * The Exness MetaTrader 5 terminal.
2. Open MT5, log in to your **Exness demo** account, and keep MT5 open. In *Tools > Options > Expert
   Advisors*, tick "Allow algorithmic trading" (the bot checks this, and stays read-only in SIGNAL_ONLY anyway).
3. In PowerShell:

   ```powershell
   git clone https://github.com/gybrol/XAUUSD-TRADING-SYSTEM.git
   cd XAUUSD-TRADING-SYSTEM
   git checkout phase-15-free-preview      # until every PR is merged into main
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[web,desktop]"
   xauusd-bot check                        # should report CONNECTED and your DEMO account
   ```

4. Start the engine and leave this window open:

   ```powershell
   xauusd-bot engine
   ```

5. Open a **second** PowerShell window in the same folder, run `.\.venv\Scripts\Activate.ps1`, then:

   ```powershell
   xauusd-bot web        # opens http://localhost:8501 in your browser
   # or: xauusd-bot desktop
   ```

`http://localhost:8501` works only on the PC where steps 4 and 5 are running, and only while they run.
If the browser shows "HTTP Error 404" or "can't reach this page", the dashboard is not running on that
PC (step 5), or another program is using the port. To stop, press Ctrl+C in both windows. For the
emergency stop, use the red STOP ALL TRADING button or `xauusd-bot stop-trading`.

When you get a VPS, follow `docs/VPS_SETUP.md`. It runs the same bot as a Windows service that restarts itself.
