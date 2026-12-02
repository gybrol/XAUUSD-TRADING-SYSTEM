import { ReactNode, useEffect, useState } from "react";

export const fmt = (v: number | null | undefined, d = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "-" : v.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

export const money = (v: number | null | undefined, cur = "") =>
  v === null || v === undefined ? "-" : `${v < 0 ? "-" : ""}${Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${cur ? " " + cur : ""}`;

export const MODE_LABEL: Record<string, string> = {
  SIGNAL_ONLY: "Signals only",
  MANUAL_APPROVAL: "Manual",
  FULL_AUTO: "Auto",
};

export function serverTime(t: number): string {
  return new Date(t * 1000).toISOString().slice(5, 16).replace("T", " ");
}

const paths: Record<string, string> = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z",
  scan: "M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2M7 12h10M12 7v10",
  chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  trades: "M4 6h16M4 12h16M4 18h10",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  stop: "M7 3h10l4 4v10l-4 4H7l-4-4V7z M9 9h6v6H9z",
};

export function Icon({ name }: { name: keyof typeof paths | string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={paths[name] ?? ""} />
    </svg>
  );
}

export function Ring({ value, max = 100, color }: { value: number; max?: number; color?: string }) {
  return (
    <div className="ring" style={{ ["--p" as string]: (value / max) * 100, ["--c" as string]: color }}>
      <span className="num">{value}</span>
    </div>
  );
}

export function Modal({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="overlay" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal onClick={(e) => e.stopPropagation()}>{children}</div>
    </div>
  );
}

/** A modal that asks the user to type an exact phrase before a risky action. */
export function TypeToConfirm({ title, children, phrase, action, danger, onConfirm, onClose }: {
  title: string; children: ReactNode; phrase: string; action: string; danger?: boolean;
  onConfirm: (typed: string) => Promise<void> | void; onClose: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const ok = typed.trim().toUpperCase() === phrase;
  return (
    <Modal onClose={onClose}>
      <h2>{title}</h2>
      {children}
      <div className="field">
        <label htmlFor="confirm">Type <b className="gold">{phrase}</b> to confirm</label>
        <input id="confirm" autoComplete="off" autoCapitalize="characters" value={typed} onChange={(e) => setTyped(e.target.value)} />
      </div>
      <div className="row">
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className={`btn ${danger ? "danger" : "primary"}`} style={{ flex: 1 }} disabled={!ok || busy}
          onClick={async () => { setBusy(true); try { await onConfirm(typed); } finally { setBusy(false); } }}>
          {action}
        </button>
      </div>
    </Modal>
  );
}
