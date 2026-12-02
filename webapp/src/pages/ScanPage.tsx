import { useCallback, useEffect, useState } from "react";
import { Client, Overview, ScanResult, Signal, waitForCommand } from "../api";
import type { Notify } from "../App";
import { fmt, MODE_LABEL, Modal, money, Ring } from "../components/ui";

const PARTS: [string, string, number][] = [
  ["htf", "HTF bias", 10], ["liquidity", "Liquidity", 15], ["sweep", "Sweep", 15], ["displacement", "Displacement", 15],
  ["structure", "Structure", 15], ["fvg", "FVG", 10], ["retracement", "Retest", 10], ["rejection", "Rejection", 5],
  ["reward_risk", "Reward/risk", 5],
];

export default function ScanPage({ ov, api, refresh, notify, onError }: {
  ov: Overview | null; api: Client; refresh: () => void; notify: Notify; onError: (e: unknown) => void;
}) {
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState(false);
  const [confirm, setConfirm] = useState<Signal | null>(null);
  const [showWatching, setShowWatching] = useState(false);
  const mode = ov?.trading.mode;

  const load = useCallback(async () => {
    try {
      setScan(await api.scan());
    } catch (e) {
      onError(e);
    }
  }, [api, onError]);

  async function runScan() {
    setBusy(true);
    const t0 = Date.now();
    await load();
    await new Promise((ok) => setTimeout(ok, Math.max(0, 700 - (Date.now() - t0))));
    setBusy(false);
    setLive(true);
  }

  useEffect(() => {
    if (!live) return;
    const id = window.setInterval(() => document.visibilityState === "visible" && load(), 3000);
    return () => window.clearInterval(id);
  }, [live, load]);

  async function trade(s: Signal) {
    try {
      const { command_id } = await api.trade(s);
      notify("Sent to the bot. It re-checks everything before placing the order...");
      const r = await waitForCommand(api, command_id);
      notify(r.status === "DONE" ? `Approved: ${s.side} ${fmt(s.volume)} lots. Watch Home for the fill.` : (r.result ?? r.status), r.status !== "DONE");
      setConfirm(null);
      load();
      refresh();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true);
    }
  }

  async function skip(s: Signal) {
    try {
      const { command_id } = await api.skip(s);
      const r = await waitForCommand(api, command_id);
      notify(r.result ?? r.status);
      load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true);
    }
  }

  const signals = scan?.signals ?? [];
  return (
    <div className="grid">
      <div className="card">
        <button className={`btn primary block big scanbtn ${busy ? "busy" : ""}`} onClick={runScan} disabled={busy}>
          {busy ? "Scanning M1 to H4..." : scan ? "Scan again" : "Scan market"}
        </button>
        <div className="row between wrap" style={{ marginTop: 10 }}>
          <span className="muted small">
            Showing setups with quality ≥ <b className="gold">{scan?.min_confidence ?? ov?.trading.min_confidence ?? 80}</b>/100
            {scan ? ` · updated ${new Date(scan.scanned_utc).toLocaleTimeString()}` : ""}
            {live ? " · live" : ""}
          </span>
          {mode && <span className={`pill ${mode === "FULL_AUTO" ? "gold" : ""}`}>{MODE_LABEL[mode]}</span>}
        </div>
        {scan?.htf_bias && <p className="muted small" style={{ marginBottom: 0 }}>{scan.htf_bias}</p>}
      </div>

      {scan && scan.conflict && (
        <div className="banner warn">⚠️ <div>Buy and sell setups are both active. M36.1 scores both 0 until one side clears.</div></div>
      )}

      {scan && signals.length === 0 && (
        <div className="card">
          <b>No high-confidence setups right now.</b>
          <p className="muted small" style={{ marginBottom: 0 }}>
            {scan.selection ?? ""}{scan.watching.length ? ` · ${scan.watching.length} developing below ${scan.min_confidence}.` : ""} The bot keeps
            scanning every second; this list updates on its own.
          </p>
        </div>
      )}

      <div className="grid two">
        {signals.map((s) => (
          <SignalCard key={s.setup_id} s={s} mode={mode} onTrade={() => setConfirm(s)} onSkip={() => skip(s)} cur={ov?.account?.currency} />
        ))}
      </div>

      {scan && scan.watching.length > 0 && (
        <div className="card">
          <button className="btn ghost block" onClick={() => setShowWatching(!showWatching)}>
            {showWatching ? "Hide" : "Show"} {scan.watching.length} developing setup{scan.watching.length > 1 ? "s" : ""} below {scan.min_confidence}
          </button>
          {showWatching && (
            <div className="list">
              {scan.watching.map((s) => (
                <div className="item" key={s.setup_id}>
                  <span className={`pill ${s.side === "BUY" ? "ok" : "bad"}`}>{s.side}</span>
                  <b>{s.timeframe}</b>
                  <div className="ellipsis muted small" style={{ flex: 1 }}>{s.phase} · {s.next_step?.replace("NEXT: ", "Next: ")}</div>
                  <b className="num">{s.quality}</b>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {confirm && (
        <Modal onClose={() => setConfirm(null)}>
          <h2>{confirm.side} {fmt(confirm.volume)} lots XAUUSD?</h2>
          <p>{confirm.timeframe} setup, quality {confirm.quality}/100, from {confirm.source_level}.</p>
          <div className="signal"><div className="levels num">
            <div><div className="k">Entry ≈</div><div className="v">{fmt(confirm.entry)}</div></div>
            <div><div className="k">Stop loss</div><div className="v sell">{fmt(confirm.stop_loss)}</div></div>
            <div><div className="k">Take profit</div><div className="v buy">{fmt(confirm.take_profit)}</div></div>
          </div></div>
          <p>Risk ≈ {money(confirm.risk_money, ov?.account?.currency)} · RR {fmt(confirm.reward_risk)}. A market order at the current price; the bot runs every check again before sending.</p>
          <div className="row">
            <button className="btn ghost" onClick={() => setConfirm(null)}>Cancel</button>
            <button className={`btn ${confirm.side === "BUY" ? "buy" : "sell"}`} style={{ flex: 1 }} onClick={() => trade(confirm)}>
              Place {confirm.side}
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function SignalCard({ s, mode, onTrade, onSkip, cur }: {
  s: Signal; mode?: string; onTrade: () => void; onSkip: () => void; cur?: string;
}) {
  const color = s.side === "BUY" ? "var(--buy)" : "var(--sell)";
  const ready = s.status === "READY";
  const parts = s.quality_parts ?? {};
  return (
    <div className="card signal">
      <div className="side-bar" style={{ background: color }} />
      <div className="row">
        <Ring value={s.quality} color={color} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="row wrap" style={{ gap: 6 }}>
            <b style={{ color, fontSize: 18 }}>{s.side}</b>
            <span className="pill">{s.timeframe}</span>
            <span className={`pill ${ready ? "ok" : "warn"}`}>{ready ? "READY" : "Developing"}</span>
          </div>
          <div className="muted small ellipsis" style={{ marginTop: 4 }}>{s.source_level} @ {fmt(s.liquidity_price)} · {s.phase}</div>
        </div>
      </div>

      {ready ? (
        <div className="levels num">
          <div><div className="k">Entry ≈</div><div className="v">{fmt(s.entry)}</div></div>
          <div><div className="k">SL</div><div className="v sell">{fmt(s.stop_loss)}</div></div>
          <div><div className="k">TP</div><div className="v buy">{fmt(s.take_profit)}</div></div>
          <div><div className="k">Lots</div><div className="v">{fmt(s.volume)}</div></div>
          <div><div className="k">RR</div><div className="v">{fmt(s.reward_risk)}</div></div>
          <div><div className="k">Risk</div><div className="v">{money(s.risk_money, cur)}</div></div>
        </div>
      ) : (
        <p className="small" style={{ margin: "12px 0" }}>
          {s.next_step?.replace("NEXT: ", "Next: ")}
          {s.risk_reason && s.risk_reason !== "SETUP NOT READY" ? <span className="gold"> · {s.risk_reason}</span> : null}
        </p>
      )}

      <details>
        <summary>Why this score</summary>
        <div className="bars" style={{ marginTop: 8 }}>
          {PARTS.map(([k, label, max]) => {
            const v = Number(parts[k] ?? 0);
            return [
              <span key={k + "l"} className="muted">{label}</span>,
              <div key={k + "t"} className="track"><div className="fill" style={{ width: `${(v / max) * 100}%` }} /></div>,
              <span key={k + "v"} className="num">{v}/{max}</span>,
            ];
          })}
        </div>
        {s.diagnostic && <p className="muted small">{s.diagnostic}</p>}
      </details>

      {ready && (
        <div className="row" style={{ marginTop: 12 }}>
          {mode === "MANUAL_APPROVAL" && (
            <>
              <button className="btn ghost" onClick={onSkip}>Skip</button>
              <button className={`btn ${s.side === "BUY" ? "buy" : "sell"}`} style={{ flex: 1 }} onClick={onTrade} disabled={!s.awaiting_approval || s.approved}>
                {s.approved ? "Approved, sending..." : s.awaiting_approval ? `Trade ${s.side}` : "Preparing..."}
              </button>
            </>
          )}
          {mode === "FULL_AUTO" && <span className="pill gold">Auto mode places this trade</span>}
          {mode === "SIGNAL_ONLY" && <span className="muted small">Signals only. Switch to Manual or Auto on Home to trade.</span>}
        </div>
      )}
    </div>
  );
}
