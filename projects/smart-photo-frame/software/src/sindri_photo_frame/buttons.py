from __future__ import annotations

import asyncio
import time
from collections.abc import Callable


class ButtonInterpreter:
    def __init__(self, debounce_seconds: float = 0.05, double_seconds: float = 0.45, long_seconds: float = 2.5):
        self.debounce_seconds = debounce_seconds
        self.double_seconds = double_seconds
        self.long_seconds = long_seconds
        self.pressed_at: float | None = None
        self.pending_short_at: float | None = None

    def press(self, now: float) -> None:
        self.pressed_at = now

    def release(self, now: float) -> str | None:
        if self.pressed_at is None:
            return None
        duration = now - self.pressed_at
        self.pressed_at = None
        if duration < self.debounce_seconds:
            return None
        if duration >= self.long_seconds:
            self.pending_short_at = None
            return "shutdown"
        if self.pending_short_at is not None and now - self.pending_short_at <= self.double_seconds:
            self.pending_short_at = None
            return "rotate"
        self.pending_short_at = now
        return None

    def flush(self, now: float) -> str | None:
        if self.pending_short_at is not None and now - self.pending_short_at > self.double_seconds:
            self.pending_short_at = None
            return "next"
        return None


class GPIOButtonAdapter:
    def __init__(self, pin: int, callback: Callable[[str], None], loop: asyncio.AbstractEventLoop):
        try:
            from gpiozero import Button
        except ImportError as error:
            raise RuntimeError("GPIO support requires: uv sync --extra gpio") from error
        self.loop = loop
        self.callback = callback
        self.interpreter = ButtonInterpreter()
        self.button = Button(pin, pull_up=True, bounce_time=0.02)
        self.button.when_pressed = lambda: self.interpreter.press(time.monotonic())
        self.button.when_released = self._released
        self._task: asyncio.Task | None = None

    def _released(self) -> None:
        action = self.interpreter.release(time.monotonic())
        if action:
            self.loop.call_soon_threadsafe(self.callback, action)

    async def run(self) -> None:
        while True:
            action = self.interpreter.flush(time.monotonic())
            if action:
                self.callback(action)
            await asyncio.sleep(0.05)

    def close(self) -> None:
        self.button.close()
