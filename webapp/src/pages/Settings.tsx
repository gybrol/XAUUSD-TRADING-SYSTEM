import { useEffect, useState } from "react";
import { Client, Connection, Overview } from "../api";
import type { Notify } from "../App";

export default function Settings({ ov, api, conn, notify, signOut, refresh }: {
  ov: Overview | null; api: Client; conn: Connection; notify: Notify; signOut: () => void; refresh: () => void;
}) {
  const current = ov?.trading.min_confidence ?? 80;
  const [conf, setConf] = useState(current);
  useEffect(() => setConf(current), [current]);

  async function saveConf() {
    try {
      notify((await api.setConfidence(conf)).message);
      setTimeout(refresh, 1200);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true);
    }
  }

  async function logoutAll() {
    try {
      await api.logoutAll();
    } finally {
      signOut();
    }
  }

  return (
    <div className="grid">
      <div className="card">
        <h3>Confidence level</h3>
        <p className="small" style={{ marginTop: 0 }}>
          Scan shows, Manual offers and Auto trades only setups with quality of at least <b className="gold">{conf}</b>/100.
          M36.1's own minimum is 70; this can only be raised.
        </p>
        <input type="range" min={70} max={100} step={1} value={conf} onChange={(e) => setConf(Number(e.target.value))} aria-label="Confidence level" />
        <div className="row between small muted"><span>70 more signals</span><span>100 fewer, stronger</span></div>
        <button className="btn primary block" style={{ marginTop: 12 }} disabled={conf === current} onClick={saveConf}>Save {conf}/100</button>
      </div>

      <div className="card">
        <h3>Safety</h3>
        <ul className="small" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.6 }}>
          <li>This build trades <b>demo accounts only</b>. A live account is refused by the bot itself.</li>
          <li>Orders need <code>enable_auto_trading = true</code> in the strategy profile on your PC, as M36.1's InpEnableAutoTrading.</li>
          <li>Every M36.1 check runs before each order: risk per trade, daily loss limit, max trades, spread, one position at a time, manual and other-EA exposure.</li>
          <li>The bot never closes or modifies positions. Use your MT5 app for that.</li>
        </ul>
        {ov && ov.trading.blockers.length > 0 && (
          <>
            <p className="small" style={{ marginBottom: 4 }}><b>What blocks orders right now:</b></p>
            <ul className="small muted" style={{ margin: 0, paddingLeft: 18 }}>{ov.trading.blockers.map((b) => <li key={b}>{b}</li>)}</ul>
          </>
        )}
      </div>

      <div className="card">
        <h3>Connection</h3>
        <p className="small" style={{ marginTop: 0, wordBreak: "break-all" }}>{conn.url}</p>
        <p className="muted small">Signed in until {new Date(conn.expires * 1000).toLocaleString()}. Bot version {ov?.app_version ?? "-"}.</p>
        <div className="row wrap">
          <button className="btn" onClick={signOut}>Sign out</button>
          <button className="btn ghost" onClick={logoutAll}>Sign out all devices</button>
        </div>
      </div>

      <div className="card">
        <h3>Install on your phone</h3>
        <p className="small" style={{ margin: 0 }}>
          iPhone: open this site in Safari, tap Share, then <b>Add to Home Screen</b>. Android: open it in Chrome, tap ⋮, then
          <b> Install app</b>. It then opens full screen like any app.
        </p>
      </div>
    </div>
  );
}
