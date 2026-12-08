"""Page-based typing terminal, in the style of a retro operator terminal.

Every line types out character by character. A page clears the screen, types a command at
the prompt and the program's banner (pinned header); body lines follow and scroll under the header if the page gets long.
The renderer shows the live input prompt only once everything queued has finished typing.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

INSTANT = 1e9


@dataclass
class Line:
    text: str = ""
    style: str = "fg"        # theme colour: fg, dim, hi, warn, alert, faint
    center: bool = False
    inverse: bool = False    # green bar, dark text
    blink: bool = False
    pinned: bool = False     # part of the page header: never scrolls away
    swatch: str = ""         # CAPTCHA button colour drawn before the text


@dataclass
class Item:
    kind: str                # "line" | "wait" | "clear"
    line: Line | None = None
    cps: float = 70.0        # characters per second
    delay: float = 0.0       # pause after the line
    page: bool = False       # part of a page build (dropped if a newer page opens first)


class Terminal:
    MAX_BODY = 120

    def __init__(self, wrap: Callable[[str], list[str]] | None = None) -> None:
        self.wrap = wrap or (lambda s: [s])
        self.lines: list[Line] = []
        self.queue: list[Item] = []
        self.partial: Item | None = None
        self.typed = 0.0
        self.wait = 0.0
        self.chars = 0           # characters typed since last take_chars() (typing sound)
        self._building = False

    # ---- queueing ----------------------------------------------------------------
    def say(self, text: str = "", style: str = "fg", cps: float = 70.0, delay: float = 0.08, **kw) -> None:
        parts = self.wrap(text) if text and not kw.get("center") else [text]
        for i, part in enumerate(parts):
            self.queue.append(Item("line", Line(part, style, **kw), cps, delay if i == len(parts) - 1 else 0.0,
                                   self._building))

    def pause(self, seconds: float) -> None:
        self.queue.append(Item("wait", delay=seconds, page=self._building))

    def open_page(self, build: Callable[[], None]) -> None:
        """Queue a new page. Any page still waiting to be typed is dropped (it's already
        out of date); event output already queued still types first."""
        self.queue = [i for i in self.queue if not i.page]
        self._building = True
        try:
            build()
        finally:
            self._building = False

    def page(self, command: str, banner: str, cps: float = 140.0) -> None:
        """Clear the screen and start a session: the command is typed at the prompt at
        human speed, the program banner answers, then a row for the live status line."""
        self.queue.append(Item("clear", page=self._building))
        self.say(f"> {command}", "fg", 28.0, 0.35, pinned=True)
        self.say(f">> {banner}", "hi", cps, 0.1, pinned=True)
        self.say("", pinned=True, cps=INSTANT)      # live status row (cartridges)
        self.say("", pinned=True, cps=INSTANT)

    def run(self, items: list[Item]) -> None:
        self.queue.extend(items)

    def reset(self) -> None:
        self.queue.clear()
        self.lines.clear()
        self.partial = None
        self.wait = 0.0

    @property
    def busy(self) -> bool:
        return bool(self.queue or self.partial or self.wait > 0)

    def has_header(self) -> bool:
        return sum(1 for ln in self.lines if ln.pinned) >= 3

    def take_chars(self) -> int:
        n, self.chars = self.chars, 0
        return n

    # ---- time --------------------------------------------------------------------
    def update(self, dt: float) -> None:
        # A long backlog types faster so the screen never lags far behind the game.
        speed = 4.0 if len(self.queue) > 60 else 2.0 if len(self.queue) > 25 else 1.0
        t = dt * speed
        while t > 0:
            if self.wait > 0:
                use = min(t, self.wait)
                self.wait -= use
                t -= use
                continue
            if self.partial is not None:
                p = self.partial
                need = (len(p.line.text) - self.typed) / p.cps
                if need <= t:
                    t -= need
                    self.chars += len(p.line.text) - int(self.typed)
                    self._append(p.line)
                    self.wait = p.delay
                    self.partial = None
                else:
                    before = int(self.typed)
                    self.typed += t * p.cps
                    self.chars += int(self.typed) - before
                    t = 0
                continue
            if not self.queue:
                break
            item = self.queue.pop(0)
            if item.kind == "line":
                if item.cps >= INSTANT or not item.line.text:
                    self._append(item.line)
                    self.wait = item.delay
                else:
                    self.partial, self.typed = item, 0.0
            elif item.kind == "wait":
                self.wait = item.delay
            elif item.kind == "clear":
                self.lines.clear()

    def _append(self, line: Line) -> None:
        self.lines.append(line)
        body = [ln for ln in self.lines if not ln.pinned]
        if len(body) > self.MAX_BODY:
            drop = body[0]
            self.lines.remove(drop)

    def visible(self, rows: int) -> tuple[list[Line], list[Line]]:
        """(pinned header lines, last body lines that fit). The line being typed is
        included with only its typed characters."""
        lines = list(self.lines)
        if self.partial is not None:
            p = self.partial
            lines.append(replace(p.line, text=p.line.text[: int(self.typed)]))
        head = [ln for ln in lines if ln.pinned]
        body = [ln for ln in lines if not ln.pinned]
        room = max(0, rows - len(head))
        return head, body[-room:] if room else []
