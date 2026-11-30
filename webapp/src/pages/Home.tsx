import { useState } from "react";
import { Client, Overview, waitForCommand } from "../api";
import type { Notify } from "../App";
import ModeControl from "../components/ModeControl";
import { fmt, MODE_LABEL, Modal, money, serverTime, TypeToConfirm } from "../components/ui";

export default function Home({ ov, api, refresh, notify }: {
  ov: Overview | null; api: Client; refresh: () => void; notify: Notify;
}) {
  const [askStop, setAskStop] = useState(false);
  const [askResume, setAskResume] = useState(false);
  const acc = ov?.account;
  const cur = acc?.currency ?? "";
  const s = ov?.performance.summary;
  const connected = ov?.connection?.connected;

  async function stop() {
    try {
      notify((await api.stop("from the app")).message);
      setAskStop(false);
      refresh();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true);
    }
  }

  async function resume(typed: string) {
    try {
      const { command_id } = await api.resume(typed);
      const r = await waitForCommand(api, command_id);
      notify(r.result ?? r.status, r.status !== "DONE");
      setAskResume(false);
      refresh();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true);
    }
  }

  return (
    <div className="grid">
      <div className="card">
        <div className="row between wrap">
          <div className="row wrap">
            <span className={`pill ${connected ? "ok" : "bad"}`}><span className="dot" />{ov && ov.data_source !== "MT5" ? (connected ? "Simulation running" : "Simulation offline") : connected ? "MT5 connected" : "MT5 offline"}</span>
            {acc && <span className={`pill ${acc.is_demo ? "ok" : "bad"}`}>{acc.trade_mode_text} account</span>}
            {ov && <span className={`pill ${ov.trading.mode === "FULL_AUTO" ? "gold" : ""}`}>{MODE_LABEL[ov.trading.mode]}</span>}
            {ov?.daily_guard && !ov.daily_guard.ok && <span className="pill bad">Daily guard</span>}
          </div>
          <span className="muted small">{ov?.server_time_text ? `Server ${ov.server_time_text.slice(11, 19)}` : ""}</span>
        </div>
        {!connected && ov?.connection?.error && <p className="small sell">{ov.connection.error}</p>}
        <div className="stats" style={{ marginTop: 12 }}>
          <div className="stat"><div className="k">Balance</div><div className="v num">{money(acc?.balance)}</div></div>
          <div className="stat"><div className="k">Equity</div><div className="v num">{money(acc?.equity)}</div></div>
          <div className="stat"><div className="k">Open P/L</div><div className={`v num ${(acc?.profit ?? 0) >= 0 ? "buy" : "sell"}`}>{money(acc?.profit)}</div></div>
          <div className="stat"><div className="k">Today</div><div className={`v num ${(s?.today_net ?? 0) >= 0 ? "buy" : "sell"}`}>{money(s?.today_net)} <span className="muted small">{s ? `${s.today_trades} tr` : ""}</span></div></div>
        </div>
        {acc && <p className="muted small" style={{ margin: "10px 0 0" }}>{acc.company} · #{acc.login} · {acc.server} · 1:{acc.leverage} · {cur}</p>}
      </div>

      <div className="grid two">
        <ModeControl ov={ov} api={api} refresh={refresh} notify={notify} />
        <div className="card">
          <h3>Emergency</h3>
          {ov?.trading.paused ? (
            <>
              <p className="small" style={{ marginTop: 0 }}>
                Stopped {ov.trading.stop?.since_utc ? `at ${ov.trading.stop.since_utc.replace("T", " ").slice(0, 16)} UTC` : ""} from {ov.trading.stop?.source}.
                {ov.trading.stop?.reason ? ` Reason: ${ov.trading.stop.reason}` : ""}
              </p>
              <button className="btn block" onClick={() => setAskResume(true)}>Resume trading</button>
            </>
          ) : (
            <>
              <p className="muted small" style={{ marginTop: 0 }}>Blocks every new order at once. Open positions keep their stop loss and take profit.</p>
              <button className="btn danger block big" onClick={() => setAskStop(true)} disabled={!ov}>STOP ALL TRADING</button>
            </>
          )}
        </div>
      </div>

      <div className="card">
        <h3>Open positions ({ov?.positions.length ?? 0})</h3>
        {ov && ov.positions.length === 0 && <p className="muted small" style={{ margin: 0 }}>No open positions on {ov.symbol}.</p>}
        <div className="list">
          {ov?.positions.map((p) => (
            <div className="item" key={p.ticket}>
              <span className={`pill ${p.is_buy ? "ok" : "bad"}`}>{p.is_buy ? "BUY" : "SELL"}</span>
              <div className="ellipsis" style={{ flex: 1 }}>
                <div className="num"><b>{fmt(p.volume)}</b> @ {fmt(p.price_open)} <span className="muted small">#{p.ticket}{p.ours ? " · bot" : " · manual/other"}</span></div>
                <div className="muted small num">SL {p.sl ? fmt(p.sl) : "-"} · TP {p.tp ? fmt(p.tp) : "-"} · {p.time ? serverTime(p.time) : ""}</div>
              </div>
              <b className={`num ${p.profit >= 0 ? "buy" : "sell"}`}>{money(p.profit)}</b>
            </div>
          ))}
        </div>
        <p className="muted small" style={{ marginBottom: 0 }}>The bot never closes or changes positions (as M36.1). Close one early in your MT5 app.</p>
      </div>

      {askStop && (
        <Modal onClose={() => setAskStop(false)}>
          <h2>Stop all trading?</h2>
          <p>No new orders of any kind until you resume. Open positions stay open with their SL and TP.</p>
          <div className="row">
            <button className="btn ghost" onClick={() => setAskStop(false)}>Cancel</button>
            <button className="btn danger" style={{ flex: 1 }} onClick={stop}>STOP ALL TRADING</button>
          </div>
        </Modal>
      )}
      {askResume && ov && (
        <TypeToConfirm title="Resume trading?" phrase={ov.resume_confirmation} action="Resume"
          onClose={() => setAskResume(false)} onConfirm={resume}>
          <p>Every other safeguard still applies: trading mode, demo-only, daily guard and exposure checks.</p>
        </TypeToConfirm>
      )}
    </div>
  );
}
