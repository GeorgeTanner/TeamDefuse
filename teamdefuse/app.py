"""Main loop: wires config, module bus, Uno Q I/O, audio, game and UI together.

    python -m teamdefuse                 # hardware build, fullscreen
    python -m teamdefuse --sim --windowed   # laptop: simulated modules, CTRL+key to play (F1 = help)
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
import time
from pathlib import Path

import pygame

from .audio import Audio
from .config import load_config
from .facilitator import Facilitator
from .game import IN_GAME, Game, Phase
from .persist import Snapshots
from .ui.crt import CRT
from .ui.screens import Renderer
from .ui.theme import Theme

log = logging.getLogger("app")


def setup_logging(log_dir: Path, verbose: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-11s %(message)s")
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(log_dir / "teamdefuse.log", maxBytes=2_000_000, backupCount=5)
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError as e:
        log.warning("file logging disabled: %s", e)


def parse_args(argv):
    p = argparse.ArgumentParser(prog="teamdefuse")
    p.add_argument("--sim", action="store_true", help="simulate module boards and Uno Q I/O")
    p.add_argument("--windowed", action="store_true", help="run in a window instead of fullscreen")
    p.add_argument("--size", default="1280x720", help="window size for --windowed (default 1280x720)")
    p.add_argument("--config", action="append", type=Path, default=[], help="extra TOML config file(s)")
    p.add_argument("--fast", action="store_true", help="short boot/intro for development")
    p.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


def make_io(cfg, sim: bool):
    slots = int(cfg.get_path("slots.count", 3))
    if sim:
        from .sim import SimBus, SimHardware

        return SimBus(cfg), SimHardware(slots)
    from .bus import SerialBus
    from .hardware import BridgeHardware, NullHardware

    bus = SerialBus(cfg)
    try:
        hw = BridgeHardware(slots)
    except Exception as e:  # noqa: BLE001
        log.error("Uno Q Bridge unavailable (%s) – slots/CAPTCHA/latch DISABLED", e)
        hw = NullHardware(slots)
    return bus, hw



# Password keyboard: the password history (only while the password is active).
HISTORY_KEYS = {pygame.K_TAB: "toggle", pygame.K_UP: "sort", pygame.K_DOWN: "sort",
                pygame.K_RIGHT: "next", pygame.K_LEFT: "prev"}

# Simulator only: keyboard numpad key -> what the Pico radio keypad would send.
SIM_KEYPAD = {getattr(pygame, f"K_KP{d}"): str(d) for d in range(10)}
SIM_KEYPAD.update({pygame.K_KP_ENTER: "ENT", pygame.K_KP_PERIOD: "DEL", pygame.K_KP_MULTIPLY: "CLR"})

class App:
    def __init__(self, args) -> None:
        overrides = {"boot": {"min_duration": 2, "module_timeout": 6}, "intro": {"duration": 4}} if args.fast else None
        self.cfg = cfg = load_config(args.config, overrides)
        setup_logging(cfg.expand("persist.log_dir"), args.verbose)
        self.sim = args.sim
        if args.windowed:
            cfg["display"]["fullscreen"] = False

        pygame.init()
        pygame.display.set_caption("TeamDefuse")
        if cfg.get_path("display.fullscreen", True):
            size = (int(cfg.get_path("display.width", 0)), int(cfg.get_path("display.height", 0)))
            self.screen = pygame.display.set_mode(size, pygame.FULLSCREEN)
            pygame.mouse.set_visible(False)
        else:
            w, h = (int(x) for x in args.size.lower().split("x"))
            self.screen = pygame.display.set_mode((w, h))
        # Draw at the monitor's native resolution (crisp) unless render_scale asks for less.
        # The layout is designed on a 960x540 grid and scaled by `scale`.
        ww, wh = self.screen.get_size()
        scale = min(ww / 960, wh / 540)
        rs = cfg.get_path("display.render_scale", "native")
        if rs != "native":
            scale = min(scale, float(rs))
        logical = (round(960 * scale), round(540 * scale))
        self.logical = pygame.Surface(logical).convert()
        self.theme = Theme(str(cfg.get_path("branding.theme", "green")), scale,
                           float(cfg.get_path("display.glow", 0.3)),
                           str(cfg.get_path("display.font", "courier_prime")))
        self.renderer = Renderer(cfg, self.theme)
        self.crt = CRT(logical, self.screen.get_size(), cfg)
        self.fps = int(cfg.get_path("display.fps", 30))

        self.bus, self.hw = make_io(cfg, args.sim)
        self.audio = Audio(cfg)
        self.game = Game(cfg, self.bus, self.hw, self.audio)
        self.snaps = Snapshots(cfg.expand("persist.snapshot_file"), float(cfg.get_path("persist.resume_window", 1800)))
        # Team / company name: TEAMDEFUSE // <NAME>. Config default, overridden by the name
        # last typed in the facilitator console (kept across restarts).
        self.name_file = cfg.expand("persist.client_name_file", "~/.local/state/teamdefuse/client_name.txt")
        try:
            saved = self.name_file.read_text().strip()
            if saved:
                self.renderer.set_client(saved)
        except OSError:
            pass
        self.fac = Facilitator(self.game, cfg, self.quit, self.resume, lambda: self.snaps.load() is not None,
                               self.audio, set_name=self.set_client_name, get_name=lambda: self.renderer.client)
        self.dnp_keys = set()
        for name in cfg.get_path("keys.do_not_push", ["f13"]):
            try:
                self.dnp_keys.add(pygame.key.key_code(name))
            except ValueError:
                log.error("unknown key name in keys.do_not_push: %r", name)
        self.running = True
        self.show_sim_help = False
        self._swallow_text = False
        self._next_snap = 0.0
        self._last_tick = 0.0

    # ------------------------------------------------------------------- actions
    def quit(self) -> None:
        self.running = False

    def set_client_name(self, name: str) -> None:
        self.renderer.set_client(name)
        try:
            self.name_file.parent.mkdir(parents=True, exist_ok=True)
            self.name_file.write_text(self.renderer.client)
        except OSError as e:
            log.warning("cannot save team name: %s", e)
        log.info("team/company name set to %r", self.renderer.client)

    def resume(self) -> bool:
        snap = self.snaps.load()
        return bool(snap) and self.game.restore(snap)

    # ---------------------------------------------------------------------- input
    def handle_event(self, ev) -> None:
        g = self.game
        if ev.type == pygame.QUIT:
            if not self.cfg.get_path("display.fullscreen", True):
                self.running = False
            return
        if ev.type == pygame.TEXTINPUT:
            if self._swallow_text:             # simulator: typed on the stand-in radio keypad
                self._swallow_text = False
                return
            mods = pygame.key.get_mods()
            if not self.fac.open and not (mods & (pygame.KMOD_CTRL | pygame.KMOD_ALT)):
                g.password_text(ev.text)
            return
        if ev.type != pygame.KEYDOWN:
            return
        self._swallow_text = False
        mods = ev.mod
        ctrl, shift = mods & pygame.KMOD_CTRL, mods & pygame.KMOD_SHIFT
        if ctrl and shift and ev.key == pygame.K_m:
            self.fac.toggle()
            return
        if ev.key in self.dnp_keys:
            g.do_not_push()
            return
        if self.fac.open:
            self.fac.handle_key(ev)
            return
        if ctrl and shift and ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if g.phase == Phase.STANDBY:
                g.start_game()
            else:
                g.skip_intro()
            return
        if self.sim:
            if ev.key == pygame.K_F1:
                self.show_sim_help = not self.show_sim_help
                return
            if ctrl:
                from .sim import SIM_KEYS

                entry = SIM_KEYS.get(pygame.key.name(ev.key))
                if entry:
                    entry[1](self.bus, self.hw, g)
                return
        # The radio passcode comes ONLY from the Pico keypad (bus messages, see Game.numpad_key);
        # the keyboard never reaches it. In the simulator the keyboard's numpad plays that keypad.
        if self.sim and ev.key in SIM_KEYPAD:
            self._swallow_text = True          # its TEXTINPUT must not reach the password
            self.bus.keypad(SIM_KEYPAD[ev.key])
            return
        if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            g.password_submit()
        elif ev.key == pygame.K_BACKSPACE:
            g.password_backspace()
        elif ev.key in HISTORY_KEYS:             # password history (password phase only)
            g.history_key(HISTORY_KEYS[ev.key])

    # ----------------------------------------------------------------------- loop
    def step(self, now: float) -> None:
        for ev in pygame.event.get():
            self.handle_event(ev)
        self.bus.poll(now)
        self.hw.poll(now)
        self.game.update(now)
        self.audio.update(now)

        g = self.game
        if g.phase in IN_GAME and now >= self._next_snap:
            self._next_snap = now + 5
            self.snaps.save(g.snapshot())
        elif g.phase in (Phase.WIN, Phase.LOSE):
            self.snaps.clear()

        glitch = self.renderer.draw(self.logical, g, self.audio, now, self.crt)
        # Terminal typing sound: a soft tick while characters are appearing.
        if self.renderer.take_chars() and now - self._last_tick >= 0.045:
            self._last_tick = now
            self.audio.sfx("tick")
        if self.fac.open:
            self.fac.draw(self.logical, self.renderer, now)
            glitch = 0.0                    # keep the console readable
        if self.sim:
            self.draw_sim_seg(now)
            self.draw_sim_lightboard(now)
        if self.sim and self.show_sim_help:
            self.draw_sim_help()
        self.crt.present(self.logical, self.screen, glitch, now)
        pygame.display.flip()

    def draw_sim_seg(self, now: float) -> None:
        """Simulator only: what the Lightboard's seven-segment display is showing (the radio
        passcode), drawn in the bottom-right corner since there's no real display."""
        from .sim import seg_patterns

        sm = getattr(self.bus, "mods", {}).get(self.game.seg_module)
        if sm is None or not sm.seg[0]:
            return
        text, blink = sm.seg
        r, th = self.renderer, self.theme
        rect = pygame.Rect(794, 448, 150, 74)
        r.shade(self.logical, rect, 240)
        r.box(self.logical, rect, th.warn, title="SIM 7-SEG", fill=False)
        on_col, off_col = (255, 40, 30), (55, 12, 10)
        lit = not blink or int(now * 4) % 2 == 0
        w, h, k = 16, 30, 3
        for i, pat in enumerate(seg_patterns(text)):
            x, y = rect.left + 14 + i * (w + 6), rect.top + 26
            segs = [(x + k, y, w - 2 * k, k), (x + w - k, y + k, k, h // 2 - k),
                    (x + w - k, y + h // 2, k, h // 2 - k), (x + k, y + h - k, w - 2 * k, k),
                    (x, y + h // 2, k, h // 2 - k), (x, y + k, k, h // 2 - k),
                    (x + k, y + h // 2 - k // 2, w - 2 * k, k)]
            for bit, seg in enumerate(segs):
                r.fill(self.logical, on_col if lit and pat & (1 << bit) else off_col, seg)

    def draw_sim_lightboard(self, now: float) -> None:
        """Simulator only: the Lightboard's lamps, so its CAPTCHA clues (cursor, scans, fault
        scan) can be seen without the real board. Hidden until the CAPTCHA has started."""
        sm = getattr(self.bus, "mods", {}).get("LIGHTBOARD")
        if sm is None or sm.lamps is None or self.game.modules["CAPTCHA"].state.value == "LOCKED" \
                or self.game.phase not in IN_GAME:
            return
        r, th = self.renderer, self.theme
        cell = 11
        rect = pygame.Rect(164, 416, 148, 24 + 7 * cell + 8)      # over the system trace
        r.shade(self.logical, rect, 240)
        r.box(self.logical, rect, th.warn, title="SIM LIGHTBOARD", fill=False)
        solved = sm.state == "SOLVED"
        lit = set() if not sm.enabled and not solved else sm.lamps.lit(sm.now)
        x0 = rect.centerx - 4 * cell
        for row in range(7):
            for col in range(8):
                on = solved or (col, row) in lit
                r.circle(self.logical, (255, 200, 90) if on else (60, 45, 20),
                         (x0 + col * cell + cell / 2, rect.top + 22 + row * cell + cell / 2), cell * 0.38)

    def draw_sim_help(self) -> None:
        from .sim import SIM_KEYPAD_HELP, SIM_KEYS

        r, th = self.renderer, self.theme
        rect = pygame.Rect(10, 36, 430, 26 + 18 * (len(SIM_KEYS) + 4))
        r.shade(self.logical, rect, 230)
        r.box(self.logical, rect, th.warn, title="SIMULATOR (HOLD L-CTRL)", fill=False)
        y = rect.top + 14
        for k, (desc, _) in SIM_KEYS.items():
            r.t(self.logical, f"CTRL+{k.upper():<2} {desc}", (rect.left + 12, y), 18, th.fg, glow=False)
            y += 18
        for line in (SIM_KEYPAD_HELP.upper(), "CTRL+SHIFT+M  FACILITATOR CONSOLE", "CTRL+SHIFT+ENTER  START / SKIP INTRO", "F1  HIDE THIS"):
            r.t(self.logical, line, (rect.left + 12, y), 18, th.warn, glow=False)
            y += 18

    def run(self) -> int:
        clock = pygame.time.Clock()
        self.bus.start()
        self.hw.start()
        self.audio.start_ambience()
        self.audio.sfx("boot")
        errors = 0
        while self.running:
            try:
                self.step(time.monotonic())
                errors = 0
            except Exception:  # noqa: BLE001 – keep the show running; systemd restarts us if this persists
                errors += 1
                log.exception("frame error (%d in a row)", errors)
                if errors > 100:
                    raise
            clock.tick(self.fps)
        self.bus.stop()
        self.hw.stop()
        pygame.quit()
        return 0


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    return App(args).run()
