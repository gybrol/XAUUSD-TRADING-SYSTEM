import { useEffect, useState } from "react";
import { BotEvent, Client, Overview } from "../api";
import { fmt, money, serverTime } from "../components/ui";

export default function Trades({ ov, api }: { ov: Overview | null; api: Client }) {
  const [events, setEvents] = useState<BotEvent[]>([]);
  const s = ov?.performance.summary;
  const cur = ov?.account?.currency ?? "";

  useEffect(() => {
    const load = () => api.events(60).then(setEvents).catch(() => undefined);
    load();
    const id = window.setInterval(load, 8000);
    return () => window.clearInterval(id);
  }, [api]);

  return (
    <div className="grid">
      <div className="card">
        <h3>Last 30 days (bot trades)</h3>
        <div className="stats">
          <div className="stat"><div className="k">Net</div><div className={`v num ${(s?.net ?? 0) >= 0 ? "buy" : "sell"}`}>{money(s?.net)}</div></div>
          <div className="stat"><div className="k">Trades</div><div className="v num">{s?.trades ?? "-"}</div></div>
          <div className="stat"><div className="k">Win rate</div><div className="v num">{s ? `${fmt(s.win_rate, 0)}%` : "-"}</div></div>
          <div className="stat"><div className="k">Profit factor</div><div className="v num">{s?.profit_factor ? fmt(s.profit_factor) : "-"}</div></div>
          <div className="stat"><div className="k">Avg win</div><div className="v num buy">{money(s?.average_win)}</div></div>
          <div className="stat"><div className="k">Avg loss</div><div className="v num sell">{money(s?.average_loss)}</div></div>
          <div className="stat"><div className="k">Max drawdown</div><div className="v num">{money(s?.max_drawdown)}</div></div>
          <div className="stat"><div className="k">Currency</div><div className="v">{cur || "-"}</div></div>
        </div>
      </div>

      <div className="card">
        <h3>Closed trades</h3>
        {ov && ov.performance.trades.length === 0 && <p className="muted small" style={{ margin: 0 }}>No closed bot trades in the last 30 days.</p>}
        <div className="list">
          {ov?.performance.trades.map((t) => (
            <div className="item" key={t.position_id}>
              <span className={`pill ${t.side === "BUY" ? "ok" : "bad"}`}>{t.side}</span>
              <div className="ellipsis" style={{ flex: 1 }}>
                <div className="num">{fmt(t.volume)} · {fmt(t.open_price)} → {fmt(t.close_price)}</div>
                <div className="muted small">{serverTime(t.close_time)} · {t.exit_reason || "closed"}{t.source ? ` · ${t.source}` : ""}</div>
              </div>
              <b className={`num ${t.net >= 0 ? "buy" : "sell"}`}>{money(t.net)}</b>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3>Orders sent</h3>
        {ov && ov.orders.length === 0 && <p className="muted small" style={{ margin: 0 }}>No orders yet.</p>}
        <div className="list">
          {ov?.orders.map((o) => (
            <div className="item" key={o.id}>
              <span className={`pill ${o.status === "ACCEPTED" ? "ok" : o.status === "SENDING" ? "warn" : "bad"}`}>{o.status}</span>
              <div className="ellipsis" style={{ flex: 1 }}>
                <div className="num">{o.side} {fmt(o.volume)} · {o.timeframe} · SL {fmt(o.stop_loss)} TP {fmt(o.take_profit)}</div>
                <div className="muted small ellipsis">{o.created_utc.replace("T", " ").slice(0, 19)} UTC · {o.mode}</div>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3>Bot activity</h3>
        <div className="list">
          {events.map((e) => (
            <div className="item" key={e.id} style={{ alignItems: "flex-start" }}>
              <span className="pill" style={{ minWidth: 0 }}>{e.category}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="small" style={{ wordBreak: "break-word" }}>{e.message}</div>
                <div className="muted small">{e.created_utc.replace("T", " ").slice(5, 19)} · {e.event}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
