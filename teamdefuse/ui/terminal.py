"""A scrolling text terminal: lines are printed one by one (code dumps scroll fast,
headlines are typed out). The whole in-game display is this terminal plus a status bar."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass
class Line:
    text: str
    style: str = "fg"      # theme colour name: fg, dim, hi, warn, alert, faint


@dataclass
class Item:
    kind: str              # "line" | "replace" (overwrite last line) | "type" | "wait" | "clear"
    text: str = ""
    style: str = "fg"
    cps: float = 60.0      # typing speed for "type"
    delay: float = 0.0     # pause after the item


class Terminal:
    def __init__(self, max_lines: int = 300) -> None:
        self.lines: deque[Line] = deque(maxlen=max_lines)
        self.queue: deque[Item] = deque()
        self.partial: Item | None = None
        self.typed = 0.0
        self.wait = 0.0

    # ---- output ------------------------------------------------------------------
    def line(self, text: str = "", style: str = "fg", delay: float = 0.03) -> None:
        self.queue.append(Item("line", text, style, delay=delay))

    def type(self, text: str, style: str = "hi", cps: float = 45.0, delay: float = 0.25) -> None:
        self.queue.append(Item("type", text, style, cps=cps, delay=delay))

    def pause(self, seconds: float) -> None:
        self.queue.append(Item("wait", delay=seconds))

    def clear(self, now: bool = False) -> None:
        if now:
            self.queue.clear()
            self.lines.clear()
            self.partial = None
            self.wait = 0.0
        else:
            self.queue.append(Item("clear"))

    def run(self, script: list[Item]) -> None:
        self.queue.extend(script)

    @property
    def busy(self) -> bool:
        return bool(self.queue or self.partial or self.wait > 0)

    # ---- time --------------------------------------------------------------------
    def update(self, dt: float) -> None:
        # Never fall far behind: a long backlog is played faster.
        speed = 4.0 if len(self.queue) > 120 else 2.0 if len(self.queue) > 60 else 1.0
        t = dt * speed
        while t > 0:
            if self.wait > 0:
                use = min(t, self.wait)
                self.wait -= use
                t -= use
                continue
            if self.partial is not None:
                p = self.partial
                need = (len(p.text) - self.typed) / p.cps
                if need <= t:
                    t -= need
                    self.lines.append(Line(p.text, p.style))
                    self.wait = p.delay
                    self.partial = None
                else:
                    self.typed += t * p.cps
                    t = 0
                continue
            if not self.queue:
                break
            item = self.queue.popleft()
            if item.kind == "line":
                self.lines.append(Line(item.text, item.style))
                self.wait = item.delay
            elif item.kind == "replace":
                if self.lines:
                    self.lines[-1] = Line(item.text, item.style)
                else:
                    self.lines.append(Line(item.text, item.style))
                self.wait = item.delay
            elif item.kind == "type":
                self.partial, self.typed = item, 0.0
            elif item.kind == "wait":
                self.wait = item.delay
            elif item.kind == "clear":
                self.lines.clear()

    def visible(self, n: int) -> list[Line]:
        """Last n lines, including the one being typed (without its tail)."""
        out = list(self.lines)[-n:]
        if self.partial is not None:
            out.append(Line(self.partial.text[: int(self.typed)], self.partial.style))
            out = out[-n:]
        return out
