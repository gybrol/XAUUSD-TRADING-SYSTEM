import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, client, Connection, loadConnection, Overview, saveConnection } from "./api";
import { fmt, Icon } from "./components/ui";
import ChartPage from "./pages/ChartPage";
import Home from "./pages/Home";
import Login from "./pages/Login";
import ScanPage from "./pages/ScanPage";
import Settings from "./pages/Settings";
import Trades from "./pages/Trades";

const TABS = [
  { id: "home", label: "Home" },
  { id: "scan", label: "Scan" },
  { id: "chart", label: "Chart" },
  { id: "trades", label: "Trades" },
  { id: "settings", label: "Settings" },
] as const;
type Tab = (typeof TABS)[number]["id"];

export type Notify = (text: string, bad?: boolean) => void;

function initialTab(): Tab {
  const h = window.location.hash.slice(1);
  return (TABS.find((t) => t.id === h)?.id ?? "home") as Tab;
}

export default function App() {
  const [conn, setConn] = useState<Connection | null>(() => loadConnection());
  const [tab, setTab] = useState<Tab>(initialTab);
  const [ov, setOv] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<{ text: string; bad?: boolean } | null>(null);
  const toastTimer = useRef<number>();
  const api = useMemo(() => (conn ? client(conn) : null), [conn]);

  const notify: Notify = useCallback((text, bad) => {
    setToast({ text, bad });
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 4000);
  }, []);

  const signOut = useCallback(() => {
    saveConnection(null);
    setConn(null);
    setOv(null);
  }, []);

  const handleError = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) {
      signOut();
      return;
    }
    setError(e instanceof Error ? e.message : String(e));
  }, [signOut]);

  const refresh = useCallback(async () => {
    if (!api) return;
    try {
      setOv(await api.overview());
      setError(null);
    } catch (e) {
      handleError(e);
    }
  }, [api, handleError]);

  useEffect(() => {
    if (!api) return;
    refresh();
    const id = window.setInterval(() => document.visibilityState === "visible" && refresh(), 3000);
    return () => window.clearInterval(id);
  }, [api, refresh]);

  useEffect(() => {
    window.history.replaceState(null, "", `#${tab}`);
  }, [tab]);

  if (!conn || !api) {
    return <Login onConnected={(c) => { saveConnection(c); setConn(c); }} />;
  }

  const tick = ov?.tick;
  const stale = ov?.data_age_seconds !== null && ov?.data_age_seconds !== undefined && ov.data_age_seconds > 30;
  const nav = TABS.map((t) => (
    <button key={t.id} className={tab === t.id ? "on" : ""} onClick={() => setTab(t.id)} aria-current={tab === t.id}>
      <Icon name={t.id} />
      <span>{t.label}</span>
    </button>
  ));

  return (
    <div className="shell">
      <nav className="side">
        <div className="brand"><img src="/icon.svg" alt="" />Gold Bot</div>
        {nav}
      </nav>
      <main className="main">
        <header className="topbar">
          <div className="brand"><img src="/icon.svg" alt="" />Gold Bot</div>
          <div className="price num">
            {tick ? (
              <>
                <b>{fmt(tick.bid, 2)}</b> <span className="muted small">/ {fmt(tick.ask, 2)}</span>
                <div className="small muted">{ov?.symbol} · spread {tick.spread_points} pts</div>
              </>
            ) : <span className="muted small">{ov ? "No price" : "Connecting..."}</span>}
          </div>
        </header>

        {error && <div className="banner bad">⚠️ <div>{error}</div></div>}
        {!error && stale && (
          <div className="banner warn">⚠️ <div>The bot's data is {Math.round(ov!.data_age_seconds!)} s old. The engine on your PC may have stopped.</div></div>
        )}
        {ov && ov.data_source !== "MT5" && (
          <div className="banner info">ℹ️ <div><b>Simulation:</b> generated prices and a simulated broker, not MT5. Nothing is sent to any broker.</div></div>
        )}
        {ov?.trading.paused && (
          <div className="banner bad">⛔ <div><b>STOP ALL TRADING is on.</b> No new orders. Resume from Home.</div></div>
        )}

        {tab === "home" && <Home ov={ov} api={api} refresh={refresh} notify={notify} />}
        {tab === "scan" && <ScanPage ov={ov} api={api} refresh={refresh} notify={notify} onError={handleError} />}
        {tab === "chart" && <ChartPage api={api} onError={handleError} />}
        {tab === "trades" && <Trades ov={ov} api={api} />}
        {tab === "settings" && <Settings ov={ov} api={api} conn={conn} notify={notify} signOut={signOut} refresh={refresh} />}
      </main>
      <nav className="bottomnav">{nav}</nav>
      {toast && <div className={`toast ${toast.bad ? "bad" : ""}`} role="status">{toast.text}</div>}
    </div>
  );
}
