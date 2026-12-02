// Client for the bot's app server (xauusd_bot/api/app_api.py) running on the user's PC behind a tunnel.

export type Mode = "SIGNAL_ONLY" | "MANUAL_APPROVAL" | "FULL_AUTO";

export interface Signal {
  setup_id: string;
  timeframe: string;
  side: "BUY" | "SELL";
  quality: number;
  quality_parts: Record<string, number | string> | null;
  phase: string;
  status: "READY" | "DEVELOPING";
  selected: boolean;
  source_level: string | null;
  liquidity_price: number | null;
  next_step: string | null;
  diagnostic: string | null;
  risk_reason: string | null;
  entry: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  volume: number | null;
  reward_risk: number | null;
  risk_money: number | null;
  awaiting_approval: boolean;
  approved: boolean;
}

export interface ScanResult {
  scanned_utc: string;
  data_age_seconds: number | null;
  min_confidence: number;
  ea_minimum: number;
  selection: string | null;
  htf_bias: string | null;
  conflict: boolean;
  signals: Signal[];
  watching: Signal[];
}

export interface Position {
  ticket: number;
  symbol: string;
  magic: number;
  is_buy: boolean;
  volume: number;
  price_open: number;
  sl: number;
  tp: number;
  profit: number;
  swap: number;
  time: number;
  ours: boolean;
}

export interface ClosedTrade {
  position_id: number;
  side: string;
  volume: number;
  open_time: number;
  open_price: number;
  close_time: number;
  close_price: number;
  net: number;
  exit_reason: string;
  setup_id?: string | null;
  source?: string | null;
}

export interface Order {
  id: number;
  created_utc: string;
  setup_id: string;
  timeframe: string;
  side: string;
  volume: number;
  stop_loss: number;
  take_profit: number;
  mode: string;
  status: string;
  price?: number | null;
  comment?: string | null;
}

export interface Overview {
  data_age_seconds: number | null;
  created_utc: string;
  app_version: string;
  data_source: string;
  symbol: string;
  connection: { connected: boolean; error: string } | null;
  account: {
    login: number; server: string; company: string; currency: string; leverage: number;
    balance: number; equity: number; margin: number; margin_free: number; profit: number;
    trade_mode_text: string; is_demo: boolean;
  } | null;
  tick: { bid: number; ask: number; spread_points: number; time_text: string; max_spread_points: number;
    spread_within_m36_limit: boolean } | null;
  server_time_text: string;
  trading: {
    mode: Mode; enable_auto_trading: boolean; account_is_demo: boolean; paused: boolean;
    stop: { since_utc: string; source: string; reason: string } | null; can_send: boolean; blockers: string[];
    min_confidence: number; approval_timeout_seconds: number;
    proposal: (Signal & { approved: boolean }) | null; last_result: unknown; app_controls: boolean;
  };
  daily_guard: { ok: boolean; reason: string } | null;
  positions: Position[];
  orders: Order[];
  performance: {
    summary: {
      trades: number; wins: number; losses: number; win_rate: number; net: number; profit_factor: number | null;
      average_win: number; average_loss: number; max_drawdown: number; today_net: number; today_trades: number;
      equity_curve: [number, number][];
    } | null;
    trades: ClosedTrade[];
  };
  auto_confirmation: string;
  resume_confirmation: string;
}

export interface ChartLine { kind: "ENTRY" | "SL" | "TP" | "POSITION"; label: string; price: number }
export interface ChartMarker { time: number; kind: "SWEEP" | "OPEN" | "CLOSE"; side: string; price: number; text: string }
export interface ChartData {
  timeframe: string;
  snapshot_id: number;
  candles: [number, number, number, number, number][];
  levels: { name: string; price: number; side: "HIGH" | "LOW" }[];
  fvg: { upper: number; lower: number; from_time: number; label: string } | null;
  lines: ChartLine[];
  markers: ChartMarker[];
  timeframes: string[];
}

export interface BotEvent { id: number; created_utc: string; category: string; event: string; message: string }

const KEY = "goldbot.connection";

export interface Connection { url: string; token: string; expires: number }

export function loadConnection(): Connection | null {
  try {
    const c = JSON.parse(localStorage.getItem(KEY) || "null") as Connection | null;
    if (c && c.url && c.token && c.expires * 1000 > Date.now()) return c;
  } catch { /* storage blocked */ }
  return null;
}

/** Bot address baked in at build time (VITE_DEFAULT_BOT_URL), e.g. your fixed ngrok address. */
const DEFAULT_BOT_URL = (import.meta.env.VITE_DEFAULT_BOT_URL as string | undefined) ?? "";

export function lastUrl(): string {
  try {
    return (JSON.parse(localStorage.getItem(KEY) || "null") as Connection | null)?.url || DEFAULT_BOT_URL;
  } catch {
    return DEFAULT_BOT_URL;
  }
}

export function saveConnection(c: Connection | null): void {
  try {
    if (c) localStorage.setItem(KEY, JSON.stringify(c));
    else {
      const url = lastUrl();
      localStorage.setItem(KEY, JSON.stringify({ url, token: "", expires: 0 }));
    }
  } catch { /* storage blocked */ }
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export function normaliseUrl(raw: string): string {
  let u = raw.trim().replace(/\/+$/, "");
  if (u && !/^https?:\/\//i.test(u)) u = "https://" + u;
  return u;
}

async function request<T>(base: string, path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "ngrok-skip-browser-warning": "1",
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  let res: Response;
  try {
    res = await fetch(base + path, { ...init, headers, cache: "no-store" });
  } catch {
    throw new ApiError(0, "Can't reach your bot. Is the PC on, with the bot and the tunnel running?");
  }
  let body: unknown = null;
  try {
    body = await res.json();
  } catch { /* not JSON */ }
  if (!res.ok) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    throw new ApiError(res.status, typeof detail === "string" ? detail : `Error ${res.status}`);
  }
  return body as T;
}

export async function login(url: string, password: string): Promise<Connection> {
  const base = normaliseUrl(url);
  const r = await request<{ token: string; expires_utc: number }>(base, "/api/app/login", {
    method: "POST", body: JSON.stringify({ password }),
  });
  return { url: base, token: r.token, expires: r.expires_utc };
}

export function client(c: Connection) {
  const get = <T,>(p: string) => request<T>(c.url, p, {}, c.token);
  const post = <T,>(p: string, body: unknown = {}) =>
    request<T>(c.url, p, { method: "POST", body: JSON.stringify(body) }, c.token);
  return {
    overview: () => get<Overview>("/api/app/overview"),
    scan: () => get<ScanResult>("/api/app/scan"),
    chart: (tf: string) => get<ChartData>(`/api/app/chart?tf=${encodeURIComponent(tf)}&bars=300`),
    events: (limit = 60) => get<BotEvent[]>(`/api/app/events?limit=${limit}`),
    setMode: (mode: Mode, confirm?: string) => post<{ message: string }>("/api/app/mode", { mode, confirm }),
    setConfidence: (v: number) => post<{ message: string }>("/api/app/confidence", { min_confidence: v }),
    trade: (s: Signal) => post<{ command_id: number }>("/api/app/trade", {
      setup_id: s.setup_id, volume: s.volume, stop_loss: s.stop_loss, take_profit: s.take_profit,
    }),
    skip: (s: Signal) => post<{ command_id: number }>("/api/app/skip", {
      setup_id: s.setup_id, volume: 0, stop_loss: 0, take_profit: 0,
    }),
    command: (id: number) => get<{ status: string; result: string | null }>(`/api/app/commands/${id}`),
    stop: (reason: string) => post<{ message: string }>("/api/app/stop", { reason }),
    resume: (confirm: string) => post<{ command_id: number }>("/api/app/resume", { confirm }),
    logoutAll: () => post<{ message: string }>("/api/app/logout-all"),
  };
}

export type Client = ReturnType<typeof client>;

export async function waitForCommand(api: Client, id: number, timeoutMs = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const r = await api.command(id);
    if (r.status !== "PENDING") return r;
    await new Promise((ok) => setTimeout(ok, 700));
  }
  return { status: "PENDING", result: "The bot has not answered yet. Check the Home tab in a moment." };
}
