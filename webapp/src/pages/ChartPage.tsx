import {
  CandlestickData, ColorType, createChart, CrosshairMode, IChartApi, IPriceLine, ISeriesApi, LineStyle,
  LineWidth, SeriesMarker, Time, UTCTimestamp, WhitespaceData,
} from "lightweight-charts";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChartData, Client } from "../api";
import { bollinger, ema, macd, rsi, Series } from "../indicators";

const TFS = ["M1", "M5", "M15", "M30", "H1", "H4"];
const C = { up: "#26a69a", down: "#ef5350", text: "#8b95ab", grid: "#1a2236", gold: "#e8b931", blue: "#4f8ff7" };

type Ind = "ema20" | "ema50" | "ema200" | "bb" | "levels" | "fvg" | "trades" | "rsi" | "macd";
const IND: { id: Ind; label: string; color?: string }[] = [
  { id: "trades", label: "Trades" },
  { id: "levels", label: "Liquidity" },
  { id: "fvg", label: "FVG" },
  { id: "ema20", label: "EMA 20", color: "#4f8ff7" },
  { id: "ema50", label: "EMA 50", color: "#e8b931" },
  { id: "ema200", label: "EMA 200", color: "#c77dff" },
  { id: "bb", label: "Bollinger", color: "#5c6b8a" },
  { id: "rsi", label: "RSI 14" },
  { id: "macd", label: "MACD" },
];
const DEFAULT_ON: Ind[] = ["trades", "levels", "fvg", "ema20", "ema50", "rsi"];
const STORE = "goldbot.chart";

function loadPrefs(): { tf: string; on: Ind[] } {
  try {
    const p = JSON.parse(localStorage.getItem(STORE) || "null");
    if (p && TFS.includes(p.tf) && Array.isArray(p.on)) return p;
  } catch { /* storage blocked */ }
  return { tf: "M5", on: DEFAULT_ON };
}

const LINE_COLOR: Record<string, string> = { ENTRY: C.blue, SL: C.down, TP: C.up, POSITION: "#c77dff" };

function baseOptions(el: HTMLElement) {
  return {
    autoSize: true,
    layout: { background: { type: ColorType.Solid, color: "#121826" }, textColor: C.text, fontSize: 11 },
    grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
    crosshair: { mode: CrosshairMode.Normal },
    rightPriceScale: { borderColor: "#243049" },
    timeScale: { borderColor: "#243049", timeVisible: true, secondsVisible: false, rightOffset: 6 },
    handleScale: { axisPressedMouseMove: true },
    width: el.clientWidth,
    height: el.clientHeight,
  };
}

function toLine(times: number[], s: Series): (WhitespaceData | { time: Time; value: number })[] {
  return times.map((t, i) => (s[i] === null ? { time: t as UTCTimestamp } : { time: t as UTCTimestamp, value: s[i] as number }));
}

export default function ChartPage({ api, onError }: { api: Client; onError: (e: unknown) => void }) {
  const [prefs, setPrefs] = useState(loadPrefs);
  const [data, setData] = useState<ChartData | null>(null);
  const [hover, setHover] = useState<string>("");
  const mainEl = useRef<HTMLDivElement>(null);
  const subEl = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const sub = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const overlays = useRef<ISeriesApi<"Line">[]>([]);
  const subSeries = useRef<ISeriesApi<"Line" | "Histogram">[]>([]);
  const priceLines = useRef<IPriceLine[]>([]);
  const fitted = useRef<string>("");
  const on = (i: Ind) => prefs.on.includes(i);
  const showSub = on("rsi") || on("macd");

  useEffect(() => {
    try { localStorage.setItem(STORE, JSON.stringify(prefs)); } catch { /* storage blocked */ }
  }, [prefs]);

  const load = useCallback(async () => {
    try {
      setData(await api.chart(prefs.tf));
    } catch (e) {
      onError(e);
    }
  }, [api, prefs.tf, onError]);

  useEffect(() => {
    load();
    const id = window.setInterval(() => document.visibilityState === "visible" && load(), 4000);
    return () => window.clearInterval(id);
  }, [load]);

  // create / destroy the charts
  useEffect(() => {
    if (!mainEl.current) return;
    const c = createChart(mainEl.current, baseOptions(mainEl.current));
    candles.current = c.addCandlestickSeries({
      upColor: C.up, downColor: C.down, borderVisible: false, wickUpColor: C.up, wickDownColor: C.down,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
    });
    c.subscribeCrosshairMove((p) => {
      const d = p.seriesData.get(candles.current!) as CandlestickData | undefined;
      setHover(d ? `O ${d.open.toFixed(2)}  H ${d.high.toFixed(2)}  L ${d.low.toFixed(2)}  C ${d.close.toFixed(2)}` : "");
    });
    chart.current = c;
    return () => {
      c.remove();
      chart.current = null;
      candles.current = null;
      overlays.current = [];
      priceLines.current = [];
      fitted.current = "";
    };
  }, []);

  useEffect(() => {
    if (!showSub || !subEl.current || !chart.current) return;
    const s = createChart(subEl.current, { ...baseOptions(subEl.current), timeScale: { visible: false } });
    sub.current = s;
    const main = chart.current;
    const sync = (r: ReturnType<IChartApi["timeScale"]>["getVisibleLogicalRange"] extends () => infer R ? R : never) => {
      if (r) s.timeScale().setVisibleLogicalRange(r);
    };
    main.timeScale().subscribeVisibleLogicalRangeChange(sync);
    return () => {
      main.timeScale().unsubscribeVisibleLogicalRangeChange(sync);
      s.remove();
      sub.current = null;
      subSeries.current = [];
    };
  }, [showSub]);

  // draw
  useEffect(() => {
    const c = chart.current;
    const cs = candles.current;
    if (!c || !cs || !data) return;
    const times = data.candles.map((k) => k[0]);
    const close = data.candles.map((k) => k[4]);
    cs.setData(data.candles.map(([t, o, h, l, cl]) => ({ time: t as UTCTimestamp, open: o, high: h, low: l, close: cl })));

    overlays.current.forEach((s) => c.removeSeries(s));
    overlays.current = [];
    const line = (s: Series, color: string, width: LineWidth = 1, style = LineStyle.Solid) => {
      const l = c.addLineSeries({ color, lineWidth: width, lineStyle: style, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      l.setData(toLine(times, s));
      overlays.current.push(l);
    };
    if (on("ema20")) line(ema(close, 20), "#4f8ff7");
    if (on("ema50")) line(ema(close, 50), C.gold);
    if (on("ema200")) line(ema(close, 200), "#c77dff");
    if (on("bb")) {
      const b = bollinger(close, 20, 2);
      line(b.upper, "#5c6b8a", 1, LineStyle.Dashed);
      line(b.mid, "#5c6b8a", 1, LineStyle.Dotted);
      line(b.lower, "#5c6b8a", 1, LineStyle.Dashed);
    }
    if (on("fvg") && data.fvg) {
      const from = times.findIndex((t) => t >= data.fvg!.from_time);
      const zone = (price: number) => times.map((_, i) => (from >= 0 && i >= from ? price : null));
      line(zone(data.fvg.upper), "rgba(232,185,49,.9)", 2);
      line(zone(data.fvg.lower), "rgba(232,185,49,.9)", 2);
    }

    priceLines.current.forEach((p) => cs.removePriceLine(p));
    priceLines.current = [];
    const pl = (price: number, color: string, title: string, style = LineStyle.Dashed, width: LineWidth = 1) =>
      priceLines.current.push(cs.createPriceLine({ price, color, title, lineStyle: style, lineWidth: width, axisLabelVisible: true }));
    if (on("levels")) {
      const lo = Math.min(...data.candles.map((k) => k[3]));
      const hi = Math.max(...data.candles.map((k) => k[2]));
      const pad = (hi - lo) * 0.5;
      data.levels.filter((l) => l.price > lo - pad && l.price < hi + pad)
        .forEach((l) => pl(l.price, l.side === "HIGH" ? "rgba(239,83,80,.55)" : "rgba(38,166,154,.55)", l.name, LineStyle.Dotted));
    }
    if (on("trades")) data.lines.forEach((l) => pl(l.price, LINE_COLOR[l.kind] ?? C.blue, l.label, l.kind === "POSITION" ? LineStyle.Solid : LineStyle.Dashed, 2));

    const markers: SeriesMarker<Time>[] = [];
    if (on("trades")) {
      for (const m of data.markers) {
        const buy = m.side === "BUY" || m.side === "BULLISH";
        if (m.kind === "SWEEP") {
          markers.push({ time: m.time as UTCTimestamp, position: buy ? "belowBar" : "aboveBar", color: C.gold, shape: "circle", text: m.text });
        } else if (m.kind === "OPEN") {
          markers.push({ time: m.time as UTCTimestamp, position: buy ? "belowBar" : "aboveBar", color: buy ? C.up : C.down, shape: buy ? "arrowUp" : "arrowDown", text: m.text });
        } else {
          markers.push({ time: m.time as UTCTimestamp, position: buy ? "aboveBar" : "belowBar", color: "#c9d1e3", shape: "square", text: m.text });
        }
      }
    }
    markers.sort((a, b) => (a.time as number) - (b.time as number));
    cs.setMarkers(markers);

    const s = sub.current;
    if (s) {
      subSeries.current.forEach((x) => s.removeSeries(x));
      subSeries.current = [];
      if (on("rsi")) {
        const r = s.addLineSeries({ color: "#c77dff", lineWidth: 1, priceLineVisible: false, lastValueVisible: true });
        r.setData(toLine(times, rsi(close, 14)));
        r.createPriceLine({ price: 70, color: "rgba(239,83,80,.5)", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
        r.createPriceLine({ price: 30, color: "rgba(38,166,154,.5)", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
        subSeries.current.push(r);
      } else if (on("macd")) {
        const m = macd(close);
        const h = s.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false });
        h.setData(times.map((t, i) => (m.hist[i] === null ? { time: t as UTCTimestamp } : {
          time: t as UTCTimestamp, value: m.hist[i] as number, color: (m.hist[i] as number) >= 0 ? "rgba(38,166,154,.6)" : "rgba(239,83,80,.6)",
        })));
        const a = s.addLineSeries({ color: C.blue, lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
        a.setData(toLine(times, m.line));
        const b = s.addLineSeries({ color: C.gold, lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
        b.setData(toLine(times, m.signal));
        subSeries.current.push(h, a, b);
      }
    }

    const key = `${data.timeframe}`;
    if (fitted.current !== key) {
      fitted.current = key;
      const n = times.length;
      c.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 120), to: n + 4 });
    }
    const r = c.timeScale().getVisibleLogicalRange();
    if (r && sub.current) sub.current.timeScale().setVisibleLogicalRange(r);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, prefs.on, showSub]);

  const toggle = (i: Ind) => setPrefs((p) => {
    let next = p.on.includes(i) ? p.on.filter((x) => x !== i) : [...p.on, i];
    if (i === "rsi" && next.includes("rsi")) next = next.filter((x) => x !== "macd");
    if (i === "macd" && next.includes("macd")) next = next.filter((x) => x !== "rsi");
    return { ...p, on: next };
  });

  const last = data?.candles[data.candles.length - 1];
  return (
    <div className="grid">
      <div className="chips" role="tablist" aria-label="Timeframe">
        {TFS.map((tf) => (
          <button key={tf} className={`chip ${prefs.tf === tf ? "on" : ""}`} onClick={() => { setPrefs((p) => ({ ...p, tf })); fitted.current = ""; }}>{tf}</button>
        ))}
      </div>
      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        <div className="chartwrap">
          <div className="legend num">
            <span><b>XAUUSD {prefs.tf}</b></span>
            <span className="muted">{hover || (last ? `C ${last[4].toFixed(2)}` : "")}</span>
            {IND.filter((i) => i.color && on(i.id)).map((i) => (
              <span key={i.id}><i style={{ background: i.color }} />{i.label}</span>
            ))}
          </div>
          <div ref={mainEl} style={{ position: "absolute", inset: 0 }} />
        </div>
        {showSub && <div ref={subEl} className="subchart" />}
      </div>
      <div className="chips" aria-label="Indicators">
        {IND.map((i) => (
          <button key={i.id} className={`chip ${on(i.id) ? "on" : ""}`} onClick={() => toggle(i.id)} aria-pressed={on(i.id)}>{i.label}</button>
        ))}
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Liquidity levels, FVG zone, sweeps (gold dots), entry / SL / TP and the bot's trades come from the bot itself. EMA,
        Bollinger, RSI and MACD are calculated in the app from the same candles. Times are broker server time.
      </p>
    </div>
  );
}
