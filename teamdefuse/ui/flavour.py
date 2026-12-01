"""Terminal output scripts: the "code" that scrolls when something happens.

Each function returns a list of terminal Items. Status lines say what happened (ACCESS
GRANTED, CARTRIDGE EJECTED...) but never how to solve anything: that is the manual's job.
"""
from __future__ import annotations

import random

from .terminal import Item

HEX = "0123456789ABCDEF"


def L(text: str = "", style: str = "fg", delay: float = 0.03) -> Item:
    return Item("line", text, style, delay=delay)


def T(text: str, style: str = "hi", cps: float = 40.0, delay: float = 0.35) -> Item:
    return Item("type", text, style, cps=cps, delay=delay)


def W(seconds: float) -> Item:
    return Item("wait", delay=seconds)


class Flavour:
    def __init__(self, corp: str, ai: str, unit: str, rng: random.Random | None = None) -> None:
        self.corp, self.ai, self.unit = corp, ai, unit
        self.rng = rng or random.Random()
        self.clock = 0.0          # fake kernel timestamp for [ 123.4567] prefixes

    # ------------------------------------------------------------------ building blocks
    def h(self, n: int) -> str:
        return "".join(self.rng.choice(HEX) for _ in range(n))

    def ts(self) -> str:
        self.clock += self.rng.uniform(0.002, 0.4)
        return f"[{self.clock:10.4f}]"

    def hexdump(self, rows: int, style: str = "dim", delay: float = 0.02) -> list[Item]:
        base = self.rng.randrange(0x1000, 0xF000) * 16
        out = []
        for r in range(rows):
            data = [self.rng.randrange(256) for _ in range(16)]
            hx = " ".join(f"{b:02X}" for b in data[:8]) + "  " + " ".join(f"{b:02X}" for b in data[8:])
            asc = "".join(chr(b) if 32 <= b < 127 else "." for b in data)
            out.append(L(f"{base + r * 16:08X}  {hx}  |{asc}|", style, delay))
        return out

    def kernel(self, rows: int, style: str = "dim", delay: float = 0.05) -> list[Item]:
        verbs = ["kbus: handshake", "dma: channel", "irq: vector", "mem: page", "crypt: block",
                 "sched: task", "io: port", "bus: frame", "fs: inode", "net: carrier"]
        out = []
        for _ in range(rows):
            v = self.rng.choice(verbs)
            out.append(L(f"{self.ts()} {v} 0x{self.h(4)} {self.rng.choice(['ok', 'ok', 'ok', 'ack', 'sync'])}",
                         style, delay))
        return out

    def progress(self, label: str, steps: int = 6, style: str = "fg", delay: float = 0.09) -> list[Item]:
        """A progress bar redrawn in place, like a real terminal."""
        out = [L(f"{label:<28} [{'.' * 20}]   0%", style, delay)]
        for i in range(1, steps + 1):
            filled = int(20 * i / steps)
            out.append(Item("replace", f"{label:<28} [{'#' * filled}{'.' * (20 - filled)}] {100 * i // steps:3d}%",
                            style, delay=delay))
        return out

    def ok(self, label: str, status: str = "OK", style: str = "fg", delay: float = 0.15) -> Item:
        dots = "." * max(3, 44 - len(label))
        return L(f"{label} {dots} [{status}]", style, delay)

    def noise(self, tier: int = 0) -> Item:
        """One ambient system log line; corrupted as the AI becomes unstable."""
        lines = [
            f"{self.ts()} coolant loop B pressure {self.rng.randint(96, 104)}.{self.rng.randint(0, 9)} kPa",
            f"{self.ts()} watchdog kick 0x{self.h(4)}",
            f"{self.ts()} bus scan: {self.rng.randint(4, 6)} devices",
            f"{self.ts()} containment field variance 0.0{self.rng.randint(10, 99)}",
            f"{self.ts()} log rotate /var/log/cust.{self.rng.randint(1, 9)}",
            f"{self.ts()} heartbeat {self.h(8)}",
        ]
        text = self.rng.choice(lines)
        if tier >= 1 and self.rng.random() < 0.25 * tier:
            text = "".join(self.rng.choice("#%&@$*!?/\\<>") if c != " " and self.rng.random() < 0.2 * tier else c
                           for c in text)
        return L(text, "faint", 0.0)

    # ------------------------------------------------------------------------- scripts
    def boot_into_game(self) -> list[Item]:
        return [
            L(), T(f"> EXEC /sys/{self.ai.lower()}/arm_seq.bin", "fg", 30, 0.4),
            *self.kernel(6),
            *self.hexdump(4),
            T("!! CONTAINMENT FAULT DETECTED", "alert", 30, 0.5),
            *self.progress("ARMING DETONATOR", 8, "warn"),
            self.ok("DETONATION SEQUENCE", "ARMED", "alert"),
            self.ok("COUNTDOWN", "RUNNING", "alert", 0.5),
            L(),
            T("AUTHORISATION REQUIRED", "hi", 30, 0.2),
            L(),
        ]

    def denied(self, banner: str, attempts: int) -> list[Item]:
        return [
            L(f"{self.ts()} auth: credential mismatch (attempt {attempts:03d})", "dim", 0.05),
            L(f"ERR 0x{self.h(2)}  {banner}", "alert", 0.1),
        ]

    def solved(self, module: str, label: str, cartridge: bool) -> list[Item]:
        r = self.rng
        head = {
            "PASSWORD": [*self.progress("DECRYPTING CREDENTIAL STORE", 8), T("ACCESS GRANTED", "hi", 30, 0.4)],
            "LIGHTBOARD": [*self.progress("SYNCHRONISING GRID PHASE", 7),
                           T("POWER GRID STABILISED", "hi", 30, 0.4)],
            "RADIO": [*self.progress("DEMODULATING CARRIER", 6), *self.hexdump(6, "fg", 0.03),
                      T("SIGNAL DECRYPTED", "hi", 30, 0.4)],
            "CAPTCHA": [*self.progress("CROSS-CHECKING PERSONNEL FILE", 6),
                        T("IDENTITY VERIFIED", "hi", 30, 0.4)],
        }.get(module, [T(f"{label} COMPLETE", "hi", 30, 0.4)])
        out = [L(), *self.kernel(r.randint(4, 7)), *self.hexdump(r.randint(10, 18)), *head]
        if module == "PASSWORD":
            out += [self.ok("RELEASING AUXILIARY COMPARTMENT"), self.ok("SIGNAL RECEIVER ARRAY", "ONLINE")]
        if cartridge:
            out += [self.ok("CARTRIDGE INTEGRITY", f"CRC {self.h(8)}"), self.ok("EJECTING CARTRIDGE")]
        out.append(L())
        return out

    def captcha(self, result: str, reveal: str) -> list[Item]:
        if result == "wrong":
            return [L(f"{self.ts()} ident: response rejected", "alert", 0.1)]
        out = [L(f"{self.ts()} ident: response accepted", "fg", 0.05), *self.hexdump(3, "dim")]
        if reveal:
            out.append(T(f"FRAGMENT RECOVERED: {reveal}", "warn", 35, 0.3))
        return out

    def key_inserted(self) -> list[Item]:
        return [L(), self.ok("IDENT TERMINAL", "KEY ACCEPTED"), *self.kernel(3), L()]

    def strike(self, source: str, penalty: float) -> list[Item]:
        out = [L(f"!! FAULT 0x{self.h(4)} :: {source}", "alert", 0.1)]
        if penalty:
            out.append(L(f"!! COUNTDOWN ADVANCED -{penalty:.0f}S", "alert", 0.2))
        return out

    def cartridge(self, slot: int, n: int, total: int) -> list[Item]:
        return [
            L(f"{self.ts()} bay{slot + 1}: cartridge detected", "fg", 0.1),
            *self.hexdump(4, "dim"),
            self.ok(f"BAY {slot + 1} LOCK SOLENOID", "ENGAGED"),
            self.ok("CARTRIDGES SEATED", f"{n}/{total}", "hi", 0.3),
        ]

    def simon_start(self) -> list[Item]:
        return [
            L(), T("*** SELF-DESTRUCT SEQUENCE ENGAGED ***", "alert", 35, 0.3),
            self.ok("SUSPENDING SUBSYSTEMS", "HALTED", "alert"),
            *self.hexdump(6, "alert", 0.02),
            L(),
        ]

    def simon_noise(self) -> Item:
        msgs = ["SEQUENCE ACTIVE", "ABORT CODE REQUIRED", "CHARGE BUS ENERGISED",
                f"FAILSAFE 0x{self.h(4)} BYPASSED", "CONTAINMENT INTEGRITY FALLING"]
        return L(f"{self.ts()} !! {self.rng.choice(msgs)}", "alert", 0.0)

    def simon_end(self) -> list[Item]:
        return [L(), T("SELF-DESTRUCT ABORTED", "hi", 35, 0.3), *self.kernel(4),
                self.ok("RESUMING SUBSYSTEMS"), L()]

    def finale(self) -> list[Item]:
        return [L(), *self.hexdump(10, "warn", 0.02), T("ALL CARTRIDGES SEATED", "hi", 30, 0.3),
                self.ok("OVERRIDE BUS", "LIVE", "warn"), T("MANUAL OVERRIDE AUTHORISED", "warn", 30, 0.3), L()]

    def time_warning(self, mark: int) -> list[Item]:
        return [L(f"!! T-MINUS {mark // 60:02d}:00", "warn", 0.2)]

    def overtime(self) -> list[Item]:
        return [L("!! DETONATION WINDOW EXCEEDED :: OVERRIDE HOLD", "alert", 0.2)]

    def end(self, win: bool, reason: str, game) -> list[Item]:
        if win:
            out = [L(), *self.hexdump(12, "fg", 0.02), T("OVERRIDE ACCEPTED", "hi", 30, 0.3),
                   T("DETONATION SEQUENCE ABORTED", "hi", 30, 0.3), self.ok("CONTAINMENT", "RESTORED"), L()]
        else:
            out = [L(), T("CORE BREACH", "alert", 25, 0.3), T(reason.upper(), "alert", 30, 0.3),
                   self.ok("SIMULATION", "TERMINATED", "alert"), L()]
        out += self.mission_log(game)
        return out

    def mission_log(self, game) -> list[Item]:
        def mmss(s: float) -> str:
            s = max(0, int(s))
            return f"{s // 60:02d}:{s % 60:02d}"
        out = [L("=" * 64, "dim", 0.04), L("MISSION LOG", "hi", 0.04), L("=" * 64, "dim", 0.04)]
        skip = ("link", "cartridge released", "paused", "resumed", "instability")
        for e in game.events:
            if not any(k in e.text.lower() for k in skip):
                out.append(L(f"  {mmss(e.t)}   {e.text.upper()}", "fg", 0.06))
        out += [
            L("-" * 64, "dim", 0.04),
            L(f"  ELAPSED {mmss(game.t)}   PENALTIES {mmss(game.penalty)}   ERRORS {game.strikes}"
              f"   REMAINING {mmss(game.remaining)}", "hi", 0.04),
            L("=" * 64, "dim", 0.04),
        ]
        return out

    def resumed(self) -> list[Item]:
        return [L(), self.ok("SESSION SNAPSHOT", "RESTORED", "warn"), L()]
