"""Harakatlarni yozib olish va qayta ijro etish (oddiy regression avtomatlashtirish).

Bosish/surish/g'ildirak koordinatalari 0..1 oralig'ida saqlanadi, shuning uchun makro boshqa
sifat (max_size) bilan ham ishlaydi. Boshqa xabarlar (tugmalar, matn) xom bayt ko'rinishida saqlanadi.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import control_protocol as cp

FORMAT_VERSION = 1


@dataclass
class Macro:
    events: list[dict] = field(default_factory=list)
    device: str = ""
    created: str = ""

    @property
    def duration(self) -> float:
        return self.events[-1]["t"] if self.events else 0.0

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": FORMAT_VERSION, "device": self.device, "created": self.created,
                       "events": self.events}, f, ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, path: str) -> "Macro":
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("version") != FORMAT_VERSION or not isinstance(data.get("events"), list):
            raise ValueError("Makro fayli formati noto'g'ri")
        return cls(data["events"], data.get("device", ""), data.get("created", ""))


class MacroRecorder:
    def __init__(self):
        self.macro: Optional[Macro] = None
        self._t0 = 0.0

    @property
    def active(self) -> bool:
        return self.macro is not None

    def start(self, device: str, created: str) -> None:
        self.macro = Macro(device=device, created=created)
        self._t0 = time.monotonic()

    def stop(self) -> Optional[Macro]:
        macro, self.macro = self.macro, None
        return macro

    def _add(self, event: dict) -> None:
        if self.macro is not None:
            event["t"] = round(time.monotonic() - self._t0, 4)
            self.macro.events.append(event)

    def touch(self, action: int, nx: float, ny: float) -> None:
        self._add({"type": "touch", "action": int(action), "x": round(nx, 5), "y": round(ny, 5)})

    def scroll(self, nx: float, ny: float, h: float, v: float) -> None:
        self._add({"type": "scroll", "x": round(nx, 5), "y": round(ny, 5), "h": h, "v": v})

    def raw(self, data: bytes) -> None:
        self._add({"type": "raw", "data": data.hex()})


def event_to_bytes(event: dict, width: int, height: int) -> bytes:
    kind = event["type"]
    if kind == "touch":
        x = min(int(event["x"] * width), width - 1)
        y = min(int(event["y"] * height), height - 1)
        pressure = 0.0 if event["action"] == cp.MotionAction.UP else 1.0
        return cp.inject_touch(event["action"], x, y, width, height, pressure)
    if kind == "scroll":
        x = min(int(event["x"] * width), width - 1)
        y = min(int(event["y"] * height), height - 1)
        return cp.inject_scroll(x, y, width, height, event["h"], event["v"])
    if kind == "raw":
        return bytes.fromhex(event["data"])
    raise ValueError(f"noma'lum hodisa: {kind}")


class MacroPlayer(threading.Thread):
    """Makroni asl vaqt oralig'lari bilan ijro etadi (fon oqimida)."""

    def __init__(self, macro: Macro, send: Callable[[bytes], bool],
                 video_size: Callable[[], tuple[int, int]],
                 on_progress: Callable[[int, int], None], on_done: Callable[[str], None],
                 speed: float = 1.0, repeat: int = 1):
        super().__init__(name="macro", daemon=True)
        self.macro, self.send, self.video_size = macro, send, video_size
        self.on_progress, self.on_done = on_progress, on_done
        self.speed, self.repeat = max(0.1, speed), max(1, repeat)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        events = self.macro.events
        total = len(events) * self.repeat
        done = 0
        for _ in range(self.repeat):
            t0 = time.monotonic()
            for ev in events:
                delay = t0 + ev["t"] / self.speed - time.monotonic()
                if delay > 0 and self._stop.wait(delay):
                    return self.on_done("Makro to'xtatildi")
                if self._stop.is_set():
                    return self.on_done("Makro to'xtatildi")
                w, h = self.video_size()
                if not w or not self.send(event_to_bytes(ev, w, h)):
                    return self.on_done("Makro to'xtadi: ulanish yo'q")
                done += 1
                if done % 5 == 0 or done == total:
                    self.on_progress(done, total)
            if self._stop.wait(0.5):
                return self.on_done("Makro to'xtatildi")
        self.on_done(f"Makro tugadi ({len(events)} ta hodisa × {self.repeat})")
