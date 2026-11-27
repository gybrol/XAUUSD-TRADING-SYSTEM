"""MQL5-style series access over candles.

MT5's Python ``copy_rates_from_pos`` returns bars oldest first. MQL5 code using
``ArraySetAsSeries(rates, true)`` indexes newest first: ``r[0]`` is the forming bar,
``r[1]`` the last closed bar. ``Series`` gives the MQL5 view so ported logic reads
line for line like the EA and avoids off-by-one errors.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from .models import Candle


class Series(Sequence[Candle]):
    """Read-only, newest-first view. ``s[0]`` = forming bar, ``s[1]`` = last closed bar."""

    __slots__ = ("_bars",)

    def __init__(self, oldest_first: Sequence[Candle]):
        self._bars = tuple(oldest_first)

    @classmethod
    def from_newest_first(cls, newest_first: Sequence[Candle]) -> "Series":
        return cls(tuple(reversed(tuple(newest_first))))

    def __len__(self) -> int:
        return len(self._bars)

    def __getitem__(self, shift):  # type: ignore[override]
        if isinstance(shift, slice):
            raise TypeError("Series does not support slicing; use shifts")
        if shift < 0 or shift >= len(self._bars):
            raise IndexError(f"shift {shift} out of range (copied={len(self._bars)})")
        return self._bars[len(self._bars) - 1 - shift]

    def __iter__(self) -> Iterator[Candle]:
        for i in range(len(self)):
            yield self[i]

    def oldest_first(self) -> tuple[Candle, ...]:
        return self._bars

    def bar_shift(self, time: int, exact: bool = False) -> int:
        """Equivalent of MQL5 iBarShift on this series.

        exact=False: shift of the newest bar whose open time is <= ``time``;
        -1 if ``time`` is older than the oldest bar. exact=True: -1 unless a bar opens at ``time``.
        """
        n = len(self._bars)
        for idx in range(n - 1, -1, -1):
            t = self._bars[idx].time
            if t == time:
                return n - 1 - idx
            if t < time:
                return -1 if exact else n - 1 - idx
        return -1
