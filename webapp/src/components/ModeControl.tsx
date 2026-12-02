import { useState } from "react";
import { Client, Mode, Overview } from "../api";
import type { Notify } from "../App";
import { TypeToConfirm } from "./ui";

const OPTIONS: { mode: Mode; label: string; hint: string }[] = [
  { mode: "SIGNAL_ONLY", label: "Signals only", hint: "The bot scans and shows signals. It never trades." },
  { mode: "MANUAL_APPROVAL", label: "Manual", hint: "You tap Trade on a READY signal to place it." },
  { mode: "FULL_AUTO", label: "Auto", hint: "The bot places every READY signal at or above your confidence level." },
];

export default function ModeControl({ ov, api, refresh, notify }: {
  ov: Overview | null; api: Client; refresh: () => void; notify: Notify;
}) {
  const [confirmAuto, setConfirmAuto] = useState(false);
  const mode = ov?.trading.mode;

  async function change(m: Mode, confirm?: string) {
    try {
      const r = await api.setMode(m, confirm);
      notify(r.message);
      setConfirmAuto(false);
      setTimeout(refresh, 1200);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true);
    }
  }

  return (
    <div className="card">
      <h3>Trading mode</h3>
      <div className="seg" role="radiogroup" aria-label="Trading mode">
        {OPTIONS.map((o) => (
          <button key={o.mode} role="radio" aria-checked={mode === o.mode} disabled={!ov}
            className={`${mode === o.mode ? "on" : ""} ${o.mode === "FULL_AUTO" ? "auto" : ""}`}
            onClick={() => (o.mode === mode ? undefined : o.mode === "FULL_AUTO" ? setConfirmAuto(true) : change(o.mode))}>
            {o.label}
          </button>
        ))}
      </div>
      <p className="muted small" style={{ margin: "10px 0 0" }}>{OPTIONS.find((o) => o.mode === mode)?.hint ?? ""}</p>
      {ov && ov.trading.blockers.length > 0 && mode !== "SIGNAL_ONLY" && (
        <div className="banner warn" style={{ marginTop: 10, marginBottom: 0 }}>
          <div>
            <b>Orders are blocked right now:</b>
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {ov.trading.blockers.filter((b) => !b.startsWith("Mode SIGNAL_ONLY")).map((b) => <li key={b}>{b}</li>)}
            </ul>
          </div>
        </div>
      )}
      {confirmAuto && ov && (
        <TypeToConfirm title="Turn on auto trading?" phrase={ov.auto_confirmation} action="Start auto trading"
          onClose={() => setConfirmAuto(false)} onConfirm={(t) => change("FULL_AUTO", t)}>
          <ul>
            <li>The bot will place a trade on its own every time a setup is READY with quality of at least <b>{ov.trading.min_confidence}/100</b>.</li>
            <li>It keeps M36.1's rules: one open position at a time, risk per trade, daily loss limit, spread and exposure checks.</li>
            <li>This build trades <b>demo accounts only</b>. Live accounts are refused.</li>
            <li>You can switch back or press STOP ALL TRADING at any time.</li>
          </ul>
        </TypeToConfirm>
      )}
    </div>
  );
}
