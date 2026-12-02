import { describe, expect, it } from "vitest";
import { atr, bollinger, ema, macd, rsi, sma } from "./indicators";

const close = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.1, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28,
  46.28, 46.0, 46.03, 46.41, 46.22, 45.64, 46.21];

describe("indicators", () => {
  it("sma", () => {
    expect(sma([1, 2, 3, 4], 2)).toEqual([null, 1.5, 2.5, 3.5]);
  });

  it("ema seeds with the sma", () => {
    const e = ema([1, 2, 3, 4, 5], 3);
    expect(e.slice(0, 2)).toEqual([null, null]);
    expect(e[2]).toBeCloseTo(2);
    expect(e[3]).toBeCloseTo(3);
    expect(e[4]).toBeCloseTo(4);
  });

  it("rsi matches the StockCharts worked example (unrounded)", () => {
    const r = rsi(close, 14);
    expect(r.slice(0, 14).every((v) => v === null)).toBe(true);
    expect(r[14]).toBeCloseTo(70.46, 2);
    expect(r[15]).toBeCloseTo(66.3, 0);
  });

  it("bollinger bands surround the mean", () => {
    const b = bollinger(close, 20, 2);
    expect(b.mid[19]).toBeCloseTo(close.slice(0, 20).reduce((a, v) => a + v, 0) / 20);
    expect((b.upper[19] as number) > (b.mid[19] as number)).toBe(true);
    expect((b.mid[19] as number) - (b.lower[19] as number)).toBeCloseTo((b.upper[19] as number) - (b.mid[19] as number));
  });

  it("macd lines up with the input", () => {
    const vals = Array.from({ length: 60 }, (_, i) => 100 + Math.sin(i / 5) * 3);
    const m = macd(vals);
    expect(m.line.length).toBe(60);
    expect(m.line[24]).toBeNull();
    expect(m.line[25]).not.toBeNull();
    expect(m.signal[33]).not.toBeNull();
    expect(m.hist[33]).toBeCloseTo((m.line[33] as number) - (m.signal[33] as number));
  });

  it("atr", () => {
    const c = [[0, 10, 11, 9, 10], [1, 10, 12, 10, 11], [2, 11, 11.5, 8, 9]];
    expect(atr(c, 2)).toEqual([null, 2, 2.75]);
  });
});
