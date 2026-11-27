"""NormalizeVolumeToStep (M36.1 lines 1377-1404)."""

from __future__ import annotations

import math

from ..core.models import SymbolSpec
from ..core.mqlmath import normalize_double


def normalize_volume_to_step(volume: float, spec: SymbolSpec) -> float:
    vmin, vmax, step = spec.volume_min, spec.volume_max, spec.volume_step
    if step <= 0 or vmin <= 0 or vmax < vmin or volume <= 0:
        return 0.0
    if volume < vmin:  # never force a too-small risk size up to the minimum lot
        return 0.0
    volume = min(vmax, volume)
    normalized = math.floor((volume + 1e-10) / step) * step
    digits, check = 0, step
    while digits < 8 and abs(check - round(check)) > 1e-8:
        check *= 10.0
        digits += 1
    normalized = normalize_double(normalized, digits)
    if normalized < vmin - 1e-10 or normalized > vmax + 1e-10:
        return 0.0
    return normalized
