"""What the terminal types for each page and event.

Pages clear the screen and type a header; events append a few typed lines to the current
page. Status lines say what happened, never how to solve anything (that is the manual's
job). Edit the wording here.
"""
from __future__ import annotations

import random

from .terminal import INSTANT, Terminal

FAST = 260.0      # "code" bursts
NORMAL = 70.0     # ordinary output
SLOW = 40.0       # dramatic lines


class Flavour:
    def __init__(self, cfg, term: Terminal, rng: random.Random | None = None) -> None:
        self.corp = str(cfg.get_path("branding.corp", ""))
        self.ai = str(cfg.get_path("branding.ai_name", "CUSTODIAN"))
        self.unit = str(cfg.get_path("branding.unit_name", ""))
        self.term = term
        self.rng = rng or random.Random()

    @property
    def title(self) -> str:
        return f"{self.corp} (TM) {self.ai} UPLINK"

    def h(self, n: int) -> str:
        return "".join(self.rng.choice("0123456789ABCDEF") for _ in range(n))

    def code(self, rows: int) -> None:
        """A short burst of system output, typed fast."""
        verbs = ["MAP PAGE", "SYNC BLOCK", "FLUSH BUFFER", "VERIFY SECTOR", "LOAD VECTOR", "PATCH TABLE"]
        for _ in range(rows):
            self.term.say(f"0x{self.h(4)}  {self.rng.choice(verbs):<14} 0x{self.h(8)}  {self.h(2)} {self.h(2)} "
                          f"{self.h(2)} {self.h(2)}", "dim", FAST, 0.02)

    def ok(self, label: str, status: str = "OK", style: str = "fg", cps: float = NORMAL) -> None:
        dots = "." * max(3, 40 - len(label))
        self.term.say(f"> {label} {dots} {status}", style, cps, 0.15)

    # ================================================================ pages
    def page_standby(self) -> None:
        t = self.term
        t.reset()
        t.say(self.title, "hi", INSTANT, center=True, pinned=True)
        t.say(self.unit, "fg", INSTANT, center=True, pinned=True)
        t.say("", pinned=True, cps=INSTANT)
        t.say("", pinned=True, cps=INSTANT)
        t.say("STATUS: SECURE", "fg", NORMAL, 0.3)
        t.say("")
        t.say("AWAITING AUTHORISATION.", "fg", NORMAL, 0.1)

    def page_intro(self) -> None:
        t = self.term
        t.reset()
        t.page(self.title, "EMERGENCY BROADCAST")
        t.say("INITIALISING UPLINK......", "fg", NORMAL, 0.6)
        self.code(4)
        t.say("")
        t.say("!! CONTAINMENT FAULT DETECTED", "alert", SLOW, 0.6)
        t.say("!! DETONATION SEQUENCE ARMED", "alert", SLOW, 0.6)
        t.say("!! COUNTDOWN INITIATED", "alert", SLOW, 1.0)
        t.say("")
        t.say("OPERATOR AUTHORISATION REQUIRED.", "hi", SLOW, 0.5)

    def page_password(self, prompt: str) -> None:
        self.term.page(self.title, "ACCESS CONTROL")
        self.term.say(f"{prompt} NOW.", "fg", NORMAL, 0.2)
        self.term.say("")

    def page_radio(self, prompt: str) -> None:
        self.term.page(self.title, "SIGNAL DECRYPTION UTILITY")
        self.term.say("RECEIVER ARRAY ONLINE.", "fg", NORMAL, 0.2)
        self.term.say(f"{prompt} NOW.", "fg", NORMAL, 0.2)
        self.term.say("")

    def page_captcha(self, game) -> None:
        t, cp = self.term, game.captcha
        q = cp.current
        t.page(self.title, "PERSONNEL IDENTITY VERIFICATION")
        for frag in cp.revealed:
            t.say(f"FRAGMENT: {frag}", "warn", FAST, 0.05)
        if cp.revealed:
            t.say("")
        if q is None:
            return
        t.say(f"QUERY {cp.index + 1} OF {len(cp.questions)}:", "dim", NORMAL, 0.15)
        t.say(q.text, "hi", NORMAL, 0.3)
        t.say("")
        for i, opt in enumerate(q.options):
            name = cp.buttons[i] if i < len(cp.buttons) else ""
            t.say(f"[ {opt} ]", "fg", NORMAL, 0.1, swatch=name)
        t.say("")

    def page_idle(self) -> None:
        self.term.page(self.title, "SYSTEM STATUS")
        self.term.say("UPLINK STANDING BY.", "fg", NORMAL, 0.2)
        self.term.say("")

    def page_simon(self) -> None:
        t = self.term
        t.page(self.title, "!! EMERGENCY !!", cps=FAST)
        t.say("SELF-DESTRUCT SEQUENCE ENGAGED", "fg", SLOW, 0.4, center=True, inverse=True, blink=True)
        t.say("")
        t.say("ALL SUBSYSTEMS SUSPENDED.", "alert", NORMAL, 0.3)
        t.say("ABORT SEQUENCE REQUIRED.", "alert", NORMAL, 0.3)
        t.say("")

    def page_finale(self) -> None:
        t = self.term
        t.page(self.title, "MANUAL OVERRIDE")
        t.say("ALL CARTRIDGES SEATED.", "fg", NORMAL, 0.3)
        t.say("OVERRIDE BUS ........................... LIVE", "warn", NORMAL, 0.3)
        t.say("MANUAL OVERRIDE AUTHORISED.", "hi", SLOW, 0.5)
        t.say("")

    def page_end(self, game, win: bool) -> None:
        t = self.term
        t.page(self.title, "SYSTEM STATUS")
        if win:
            t.say("> OVERRIDE ACCEPTED.", "hi", SLOW, 0.6)
            self.code(4)
            t.say("> DETONATION SEQUENCE ABORTED.", "hi", SLOW, 0.6)
            t.say("> CONTAINMENT RESTORED.", "hi", SLOW, 0.6)
        else:
            t.say("> CORE BREACH.", "alert", SLOW, 0.6)
            t.say(f"> {game.result_reason.upper()}.", "alert", NORMAL, 0.4)
            t.say("> SIMULATION TERMINATED.", "alert", SLOW, 0.6)
        t.pause(4.0)
        self.page_log(game)

    def page_log(self, game) -> None:
        def mmss(s: float) -> str:
            s = max(0, int(s))
            return f"{s // 60:02d}:{s % 60:02d}"
        t = self.term
        t.page(self.title, "MISSION LOG")
        skip = ("link", "cartridge released", "paused", "resumed", "instability", "session started",
                "cartridge seated", "key inserted", "strike", "aborted", "do not push pressed")
        for e in game.events:
            if not any(k in e.text.lower() for k in skip):
                t.say(f"{mmss(e.t)}  {e.text.upper()}", "fg", FAST, 0.05)
        t.say("")
        t.say(f"ELAPSED {mmss(game.t)}   PENALTIES {mmss(game.penalty)}   ERRORS {game.strikes}", "hi", NORMAL, 0.1)

    # ================================================================ events
    def denied(self, attempt: str, banner: str) -> None:
        self.term.say(f"> {attempt}", "dim", INSTANT)
        self.term.say(f"> {banner}.", "alert", NORMAL, 0.2)
        self.term.say("")

    def solved(self, module: str, attempt: str, cartridge: bool) -> None:
        t = self.term
        if attempt:
            t.say(f"> {attempt}", "dim", INSTANT)
        headline = {
            "PASSWORD": "AUTHORISATION ACCEPTED.",
            "LIGHTBOARD": "POWER GRID STABILISED.",
            "RADIO": "KEY ACCEPTED. SIGNAL DECRYPTED.",
            "CAPTCHA": "IDENTITY VERIFIED.",
        }.get(module, "SUBSYSTEM RESTORED.")
        t.say(f"> {headline}", "hi", SLOW, 0.3)
        self.code(self.rng.randint(5, 8))
        if module == "PASSWORD":
            self.ok("RELEASING AUXILIARY COMPARTMENT")
        if cartridge:
            self.ok("EJECTING CARTRIDGE")
        t.say("")
        t.pause(1.2)

    def captcha(self, result: str, button: str, option: str, reveal: str) -> None:
        t = self.term
        t.say(f"> [{button}] {option}", "dim", INSTANT)
        if result == "wrong":
            t.say("> IDENTITY MISMATCH.", "alert", NORMAL, 0.6)
            return
        t.say("> RESPONSE ACCEPTED.", "fg", NORMAL, 0.2)
        if reveal:
            self.code(3)
            t.say(f"> FRAGMENT RECOVERED: {reveal}", "warn", SLOW, 0.8)
        t.pause(0.6)

    def key_inserted(self) -> None:
        self.ok("IDENT KEY", "ACCEPTED")

    def strike(self, label: str, penalty: float) -> None:
        self.term.say(f"> !! FAULT: {label}", "alert", NORMAL, 0.1)
        if penalty:
            self.term.say(f"> !! COUNTDOWN ADVANCED {penalty:.0f} SECONDS", "alert", NORMAL, 0.3)

    def cartridge(self, slot: int, n: int, total: int) -> None:
        self.code(2)
        self.ok(f"BAY {slot + 1} CARTRIDGE", "LOCKED", "hi")

    def simon_alarm(self) -> None:
        msg = self.rng.choice(["SEQUENCE ACTIVE", "ABORT SEQUENCE REQUIRED", "CHARGE BUS ENERGISED",
                               f"FAILSAFE 0x{self.h(4)} BYPASSED"])
        self.term.say(f"> !! {msg}", "alert", NORMAL, 0.1)

    def simon_end(self) -> None:
        self.term.say("> SELF-DESTRUCT ABORTED.", "hi", SLOW, 0.4)
        self.ok("RESUMING SUBSYSTEMS")
        self.term.pause(1.0)

    def time_warning(self, mark: int) -> None:
        self.term.say(f"> !! T-MINUS {mark // 60:02d}:00", "warn", NORMAL, 0.2)

    def overtime(self) -> None:
        self.term.say("> !! DETONATION WINDOW EXCEEDED. OVERRIDE HOLD.", "alert", NORMAL, 0.2)

    def resumed(self) -> None:
        self.ok("SESSION SNAPSHOT", "RESTORED", "warn")
