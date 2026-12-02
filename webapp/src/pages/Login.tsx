import { FormEvent, useEffect, useState } from "react";
import { Connection, lastUrl, login } from "../api";

export default function Login({ onConnected }: { onConnected: (c: Connection) => void }) {
  const [url, setUrl] = useState(lastUrl);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Opened from the bot's own address (ngrok or the PC itself): that address is the bot address.
  useEffect(() => {
    if (url) return;
    fetch("/api/health", { headers: { "ngrok-skip-browser-warning": "1" } })
      .then((r) => r.json())
      .then((h) => { if (h?.status === "ok") setUrl(window.location.origin); })
      .catch(() => undefined);
  }, [url]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onConnected(await login(url, password));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <form className="box card" onSubmit={submit}>
        <img className="logo" src="/icon.svg" alt="" />
        <h1>Gold Bot</h1>
        <p className="sub">Connect to the XAUUSD bot running on your PC</p>
        <div className="field">
          <label htmlFor="url">Bot address (your tunnel link)</label>
          <input id="url" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false}
            placeholder="https://your-name.ngrok-free.app" value={url} onChange={(e) => setUrl(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="pw">App password (XLS_APP_PASSWORD on your PC)</label>
          <input id="pw" type="password" autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} required />
        </div>
        {error && <div className="banner bad">{error}</div>}
        <button className="btn primary block big" disabled={busy}>{busy ? "Connecting..." : "Connect"}</button>
        <details style={{ marginTop: 16 }}>
          <summary>How does this work?</summary>
          <p className="muted small">
            MetaTrader 5 only runs on Windows, so the bot runs on your PC next to MT5. This app talks to it through
            a private HTTPS tunnel. Your password is sent once to get a sign-in token; it is never stored on this device.
            Setup steps: docs/WEB_APP.md in the repository.
          </p>
        </details>
      </form>
    </div>
  );
}
