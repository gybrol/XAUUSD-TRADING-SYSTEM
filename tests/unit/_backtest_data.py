"""M1 history containing one textbook bearish M5 setup (the Phase 3/4 scenario), for backtest tests.

Thirty quiet weekdays at 100.0, a previous day that sets PDH 101 and PDL 89, then on
Wednesday 2026-11-25 at 10:00 the six M5 bars of ``run_bearish_m5_setup`` (each split into
five M1 bars with the same M5 open/high/low/close), followed by a slide to 88.5.
"""

from __future__ import annotations

from xauusd_bot.core.models import Candle

DAY = 86400
SETUP_DAY = 1_795_564_800  # 2026-11-25 00:00 server time (Wednesday)
SETUP_START = SETUP_DAY + 10 * 3600
M5_PATTERN = [  # sweep, displacement, structure, fvg, away, rejection
    (100.0, 101.5, 99.8, 100.6),
    (100.5, 100.6, 98.5, 98.6),
    (98.6, 98.7, 97.6, 97.8),
    (97.8, 98.0, 97.0, 97.2),
    (97.3, 97.9, 97.0, 97.5),
    (98.0, 98.4, 97.8, 97.9),
]


def _bar(t: int, o: float, cl: float, spread: int = 20) -> Candle:
    return Candle(t, round(o, 3), round(max(o, cl), 3), round(min(o, cl), 3), round(cl, 3), 60, spread)


def _flat(t: int, price: float = 100.0) -> Candle:
    return Candle(t, price, price + 0.05, price - 0.05, price, 60, 20)


def _weekend(t: int) -> bool:
    return ((t // DAY) + 4) % 7 in (5, 6)  # 1970-01-01 was a Thursday


def m5_as_m1(t: int, o: float, h: float, l: float, c: float) -> list[Candle]:  # noqa: E741
    path = [(o, h), (h, l), (l, c), (c, c), (c, c)]
    return [_bar(t + k * 60, a, b) for k, (a, b) in enumerate(path)]


def sweep_without_m1_sweep(t: int) -> list[Candle]:
    """The M5 sweep bar (100.0 / 101.5 / 99.8 / 100.6) as five M1 bars, none of which sweeps PDH.

    The M1 bars that trade above 101 also close above it, and price gaps back under 101,
    so only the M5 candle shows the wick-above, close-below pattern. Otherwise M1 records
    the sweep first and the M5 observation is suppressed (M36.1 behaviour, defect D2).
    """
    return [_bar(t, 100.0, 101.5), _bar(t + 60, 101.5, 101.1), _bar(t + 120, 100.9, 99.8),
            _bar(t + 180, 99.8, 100.6), _bar(t + 240, 100.6, 100.6)]


def setup_history(slide_to: float = 88.5, days_before: int = 30) -> list[Candle]:
    m1: list[Candle] = []
    prev_day = SETUP_DAY - DAY
    t = SETUP_DAY - days_before * DAY
    while t < SETUP_START:
        if not _weekend(t):
            if t == prev_day + 12 * 3600:
                m1.append(Candle(t, 100.0, 101.0, 99.95, 100.0, 60, 20))  # PDH 101
            elif t == prev_day + 14 * 3600:
                m1.append(Candle(t, 100.0, 100.05, 89.0, 100.0, 60, 20))  # PDL 89
            else:
                m1.append(_flat(t))
        t += 60
    m1.extend(sweep_without_m1_sweep(SETUP_START))
    for k, bar in enumerate(M5_PATTERN[1:], 1):
        m1.extend(m5_as_m1(SETUP_START + k * 300, *bar))
    t = SETUP_START + len(M5_PATTERN) * 300
    price = M5_PATTERN[-1][3]
    while price > slide_to:  # 0.1 per minute down to the target
        m1.append(_bar(t, price, price - 0.1))
        price -= 0.1
        t += 60
    for _ in range(120):
        m1.append(_flat(t, round(price, 3)))
        t += 60
    return m1
