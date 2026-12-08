"""What the terminal types for each page and event.

Conventions, like a real terminal session:
    > COMMAND        typed at the prompt (the operator / the players)
    >> OUTPUT        system response
       0x4F25 ...    raw program output, indented
No names (company, AI, unit) appear on screen. Status lines say what happened, never how to
solve anything (that is the manual's job). Edit the wording here.
"""
from __future__ import annotations

import random

from .terminal import INSTANT, Terminal

FAST = 260.0      # raw output bursts
NORMAL = 70.0     # system responses
SLOW = 40.0       # dramatic lines


class Flavour:
    def __init__(self, cfg, term: Terminal, rng: random.Random | None = None) -> None:
        self.term = term
        self.rng = rng or random.Random()

    # ------------------------------------------------------------------ building blocks
    def out(self, text: str, style: str = "fg", cps: float = NORMAL, delay: float = 0.12, **kw) -> None:
        """System response line: >> TEXT"""
        self.term.say(f">> {text}" if text else "", style, cps, delay, **kw)

    def echo(self, text: str) -> None:
        """What was entered, echoed at the prompt: > TEXT"""
        self.term.say(f"> {text}", "dim", INSTANT)

    def h(self, n: int) -> str:
        return "".join(self.rng.choice("0123456789ABCDEF") for _ in range(n))

    def code(self, rows: int) -> None:
        """A short burst of raw program output, typed fast and indented."""
        verbs = ["MAP PAGE", "SYNC BLOCK", "FLUSH BUFFER", "VERIFY SECTOR", "LOAD VECTOR", "PATCH TABLE"]
        for _ in range(rows):
            self.term.say(f"   0x{self.h(4)}  {self.rng.choice(verbs):<14} 0x{self.h(8)}  {self.h(2)} {self.h(2)} "
                          f"{self.h(2)} {self.h(2)}", "dim", FAST, 0.02)

    def ok(self, label: str, status: str = "OK", style: str = "fg") -> None:
        dots = "." * max(3, 38 - len(label))
        self.out(f"{label} {dots} {status}", style, NORMAL, 0.15)

    # ================================================================ pages
    def page_standby(self) -> None:
        t = self.term
        t.reset()
        t.say("> STATUS", "fg", INSTANT, pinned=True)
        t.say(">> UNIT SECURE", "hi", INSTANT, pinned=True)
        t.say("", pinned=True, cps=INSTANT)
        t.say("", pinned=True, cps=INSTANT)
        self.out("AWAITING AUTHORISATION.", "fg", NORMAL, 0.1)

    def page_intro(self) -> None:
        t = self.term
        t.reset()
        t.page("BOOT --ARM", "EMERGENCY BROADCAST")
        self.out("INITIALISING UPLINK......", "fg", NORMAL, 0.6)
        self.code(4)
        self.out("")
        self.out("!! CONTAINMENT FAULT DETECTED", "alert", SLOW, 0.6)
        self.out("!! DETONATION SEQUENCE ARMED", "alert", SLOW, 0.6)
        self.out("!! COUNTDOWN INITIATED", "alert", SLOW, 1.0)
        self.out("")
        self.out("OPERATOR AUTHORISATION REQUIRED.", "hi", SLOW, 0.5)

    def page_password(self, prompt: str) -> None:
        self.term.page("LOGIN", "ACCESS CONTROL")
        self.out(f"{prompt} NOW.", "fg", NORMAL, 0.2)
        self.out("")

    def page_radio(self, prompt: str) -> None:
        self.term.page("RUN SIGDEC", "SIGNAL DECRYPTION UTILITY")
        self.out("RECEIVER ARRAY ONLINE.", "fg", NORMAL, 0.2)
        self.out(f"{prompt} NOW.", "fg", NORMAL, 0.2)
        self.out("")

    def page_captcha(self, game) -> None:
        t, cp = self.term, game.captcha
        q = cp.current
        t.page("RUN IDENT --VERIFY", "PERSONNEL IDENTITY VERIFICATION")
        for frag in cp.revealed:
            self.out(f"FRAGMENT: {frag}", "warn", FAST, 0.05)
        if cp.revealed:
            self.out("")
        if q is None:
            return
        self.out(f"QUERY {cp.index + 1} OF {len(cp.questions)}:", "dim", NORMAL, 0.15)
        self.out(q.text, "hi", NORMAL, 0.3)
        self.out("")
        for i, opt in enumerate(q.options):
            name = cp.buttons[i] if i < len(cp.buttons) else ""
            t.say(f"[ {opt} ]", "fg", NORMAL, 0.1, swatch=name)
        self.out("")

    def page_idle(self) -> None:
        self.term.page("STATUS", "SYSTEM STATUS")
        self.out("UPLINK STANDING BY.", "fg", NORMAL, 0.2)
        self.out("")

    def page_simon(self) -> None:
        t = self.term
        t.page("!! INTERRUPT 0x0F", "SYSTEM OVERRIDE", cps=FAST)
        t.say("SELF-DESTRUCT SEQUENCE ENGAGED", "fg", SLOW, 0.4, center=True, inverse=True, blink=True)
        self.out("")
        self.out("ALL SUBSYSTEMS SUSPENDED.", "alert", NORMAL, 0.3)
        self.out("ABORT SEQUENCE REQUIRED.", "alert", NORMAL, 0.3)
        self.out("")

    def page_finale(self) -> None:
        self.term.page("OVERRIDE --MANUAL", "MANUAL OVERRIDE")
        self.out("ALL CARTRIDGES SEATED.", "fg", NORMAL, 0.3)
        self.ok("OVERRIDE BUS", "LIVE", "warn")
        self.out("MANUAL OVERRIDE AUTHORISED.", "hi", SLOW, 0.5)
        self.out("")

    def page_end(self, game, win: bool) -> None:
        self.term.page("STATUS", "SYSTEM STATUS")
        if win:
            self.out("OVERRIDE ACCEPTED.", "hi", SLOW, 0.6)
            self.code(4)
            self.out("DETONATION SEQUENCE ABORTED.", "hi", SLOW, 0.6)
            self.out("CONTAINMENT RESTORED.", "hi", SLOW, 0.6)
        else:
            self.out("CORE BREACH.", "alert", SLOW, 0.6)
            self.out(f"{game.result_reason.upper()}.", "alert", NORMAL, 0.4)
            self.out("SIMULATION TERMINATED.", "alert", SLOW, 0.6)
        self.term.pause(4.0)
        self.page_log(game)

    def page_log(self, game) -> None:
        def mmss(s: float) -> str:
            s = max(0, int(s))
            return f"{s // 60:02d}:{s % 60:02d}"
        self.term.page("LOG --PRINT", "MISSION LOG")
        skip = ("link", "cartridge released", "paused", "resumed", "instability", "session started",
                "cartridge seated", "key inserted", "strike", "aborted", "do not push pressed")
        for e in game.events:
            if not any(k in e.text.lower() for k in skip):
                self.term.say(f"   {mmss(e.t)}  {e.text.upper()}", "fg", FAST, 0.05)
        self.out(f"ELAPSED {mmss(game.t)}   PENALTIES {mmss(game.penalty)}   ERRORS {game.strikes}", "hi")

    # ================================================================ events
    def denied(self, attempt: str, banner: str) -> None:
        self.echo(attempt)
        self.out(f"{banner}.", "alert", NORMAL, 0.2)
        self.out("")

    def solved(self, module: str, attempt: str, cartridge: bool) -> None:
        if attempt:
            self.echo(attempt)
        headline = {
            "PASSWORD": "AUTHORISATION ACCEPTED.",
            "LIGHTBOARD": "POWER GRID STABILISED.",
            "RADIO": "KEY ACCEPTED. SIGNAL DECRYPTED.",
            "CAPTCHA": "IDENTITY VERIFIED.",
        }.get(module, "SUBSYSTEM RESTORED.")
        self.out(headline, "hi", SLOW, 0.3)
        self.code(self.rng.randint(5, 8))
        if module == "PASSWORD":
            self.ok("RELEASING AUXILIARY COMPARTMENT")
        if cartridge:
            self.ok("EJECTING CARTRIDGE")
        self.out("")
        self.term.pause(1.2)

    def captcha(self, result: str, button: str, option: str, reveal: str) -> None:
        self.echo(f"[{button}] {option}")
        if result == "wrong":
            self.out("IDENTITY MISMATCH.", "alert", NORMAL, 0.6)
            return
        self.out("RESPONSE ACCEPTED.", "fg", NORMAL, 0.2)
        if reveal:
            self.code(3)
            self.out(f"FRAGMENT RECOVERED: {reveal}", "warn", SLOW, 0.8)
        self.term.pause(0.6)

    def key_inserted(self) -> None:
        self.ok("IDENT KEY", "ACCEPTED")

    def strike(self, label: str, penalty: float) -> None:
        self.out(f"!! FAULT: {label}", "alert", NORMAL, 0.1)
        if penalty:
            self.out(f"!! COUNTDOWN ADVANCED {penalty:.0f} SECONDS", "alert", NORMAL, 0.3)

    def cartridge(self, slot: int, n: int, total: int) -> None:
        self.code(2)
        self.ok(f"BAY {slot + 1} CARTRIDGE", "LOCKED", "hi")

    def simon_alarm(self) -> None:
        msg = self.rng.choice(["SEQUENCE ACTIVE", "ABORT SEQUENCE REQUIRED", "CHARGE BUS ENERGISED",
                               f"FAILSAFE 0x{self.h(4)} BYPASSED"])
        self.out(f"!! {msg}", "alert", NORMAL, 0.1)

    def simon_end(self) -> None:
        self.out("SELF-DESTRUCT ABORTED.", "hi", SLOW, 0.4)
        self.ok("RESUMING SUBSYSTEMS")
        self.term.pause(1.0)

    def time_warning(self, mark: int) -> None:
        self.out(f"!! T-MINUS {mark // 60:02d}:00", "warn", NORMAL, 0.2)

    def overtime(self) -> None:
        self.out("!! DETONATION WINDOW EXCEEDED. OVERRIDE HOLD.", "alert", NORMAL, 0.2)

    def resumed(self) -> None:
        self.ok("SESSION SNAPSHOT", "RESTORED", "warn")
