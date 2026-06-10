from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum

from corini.data import MinuteBar


class Signal(str, Enum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


@dataclass
class SmaCrossStrategy:
    """Deterministic baseline chosen to exercise the backtest harness."""

    fast_window: int = 5
    slow_window: int = 20

    def __post_init__(self) -> None:
        if self.fast_window <= 0 or self.slow_window <= 0:
            raise ValueError("windows must be positive")
        if self.fast_window >= self.slow_window:
            raise ValueError("fast_window must be smaller than slow_window")
        self._closes: deque[float] = deque(maxlen=self.slow_window)
        self._previous_fast: float | None = None
        self._previous_slow: float | None = None

    def on_bar(self, bar: MinuteBar) -> Signal:
        self._closes.append(bar.close)
        if len(self._closes) < self.slow_window:
            return Signal.HOLD

        closes = list(self._closes)
        fast = sum(closes[-self.fast_window :]) / self.fast_window
        slow = sum(closes) / self.slow_window

        signal = Signal.HOLD
        if self._previous_fast is not None and self._previous_slow is not None:
            crossed_up = self._previous_fast <= self._previous_slow and fast > slow
            crossed_down = self._previous_fast >= self._previous_slow and fast < slow
            if crossed_up:
                signal = Signal.BUY
            elif crossed_down:
                signal = Signal.SELL

        self._previous_fast = fast
        self._previous_slow = slow
        return signal
