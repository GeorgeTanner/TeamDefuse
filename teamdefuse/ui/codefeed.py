"""System trace: source code typing itself out, in the style of hackertyper.

Purely decorative. It types an endless, original C-like "firmware source" (headers,
#defines, structs, functions with loops, locks, register writes and comments) one
character at a time, so it reads like someone writing real low-level code.

* Calm: types slowly and steadily (display.trace_speed characters per second).
* Player input: every keystroke instantly dumps a chunk of code, the way hackertyper
  does, and bigger moments (a solve, a cartridge, a strike) dump whole blocks; the typing
  then stays fast for a few seconds and eases back down.
Finished lines glide up instead of jumping.
"""
from __future__ import annotations

import math
import random
from collections import deque
from typing import Iterator

CHARS_PER_ENERGY = 90       # chars dumped per unit of activity (a keystroke ~ 0.12 -> ~11 chars)
BURST_CPS = 260.0           # how fast a dumped chunk appears (fast, but still reads as typing)

SUBSYS = ["contain", "detn", "cart", "sigdec", "ident", "pwrgrid", "fuse", "lock", "core", "link"]
NOUNS = ["buf", "frame", "blk", "seq", "word", "slot", "cell", "key", "page", "chan"]
VERBS = ["sync", "flush", "arm", "probe", "seal", "verify", "decode", "latch", "purge", "map"]
REGS = ["CTRL", "STAT", "MASK", "DATA", "CFG", "IRQ", "SEED", "TIMER"]
TYPES = ["u8", "u16", "u32", "int", "size_t"]


class CodeFeed:
    def __init__(self, rng: random.Random | None = None, keep: int = 60, cps: float = 4.0) -> None:
        self.rng = rng or random.Random()
        self.lines: deque[str] = deque(maxlen=keep)
        self.base_cps = cps                 # calm typing speed (characters per second)
        self.energy = 0.0                   # raised by player activity, decays smoothly
        self.speed = 1.0                    # eased speed multiplier
        self.queue = 0.0                    # characters waiting to be dumped at BURST_CPS
        self.partial: str | None = None
        self.typed = 0.0
        self.scroll = 0.0                   # 1 -> 0 while the newest line glides into place
        self.last: float | None = None
        self.program: Iterator[str] = iter(())
        self.started = False

    # ------------------------------------------------------------------ source
    def h(self, n: int) -> str:
        return "".join(self.rng.choice("0123456789ABCDEF") for _ in range(n))

    def name(self) -> str:
        r = self.rng
        return f"{r.choice(SUBSYS)}_{r.choice(VERBS)}"

    def header(self):
        r = self.rng
        yield "/*"
        yield f" * {r.choice(SUBSYS)}.c - containment unit V-730"
        yield f" * rev {r.randint(2, 9)}.{r.randint(0, 40)}  build {self.h(6).lower()}"
        yield " */"
        for inc in r.sample(["types.h", "bus.h", "irq.h", "lock.h", "crc.h", "fuse.h",
                             "timer.h", "regs.h"], 3):
            yield f"#include <v730/{inc}>"
        yield ""

    def defines(self):
        r = self.rng
        p = r.choice(SUBSYS).upper()
        for reg in r.sample(REGS, r.randint(3, 4)):
            yield f"#define {p}_{reg:<6} 0x{self.h(4)}"
        yield f"#define {p}_RETRY  {r.randint(3, 16)}"
        yield ""

    def struct(self):
        r = self.rng
        yield f"struct {r.choice(SUBSYS)}_{r.choice(NOUNS)} {{"
        for _ in range(r.randint(3, 5)):
            yield f"\t{r.choice(TYPES):<6} {r.choice(NOUNS)}_{r.choice(['id', 'len', 'crc', 'flags', 'ttl', 'state'])};"
        yield f"\tspinlock_t lock;"
        yield "};"
        yield ""

    def loop_fn(self):
        r = self.rng
        fn, n = self.name(), r.choice(NOUNS)
        yield f"static int {fn}(dev_t *d)"
        yield "{"
        yield f"\t{r.choice(TYPES)} i, acc = 0x{self.h(4)};"
        yield ""
        yield f"\tspin_lock(&d->lock);"
        yield f"\tfor (i = 0; i < d->n_{n}; i++) {{"
        yield f"\t\tacc ^= d->{n}[i] << {r.randint(1, 7)};"
        yield f"\t\tacc  = rotl(acc, {r.randint(3, 13)});"
        if r.random() < 0.5:
            yield f"\t\tif (acc & 0x{self.h(2)})"
            yield f"\t\t\td->{n}[i] |= {r.choice(SUBSYS).upper()}_F;"
        yield "\t}"
        yield f"\tspin_unlock(&d->lock);"
        yield "\treturn acc;"
        yield "}"
        yield ""

    def reg_fn(self):
        r = self.rng
        p = r.choice(SUBSYS).upper()
        yield f"void {self.name()}(void)"
        yield "{"
        yield f"\t/* {r.choice(['quiesce', 'arm', 'reset', 'seal', 'wake'])} the {r.choice(SUBSYS)} block */"
        for reg in r.sample(REGS, 3):
            op = r.choice(["writel", "setbits", "clrbits"])
            yield f"\t{op}({p}_{reg}, 0x{self.h(4)});"
        yield f"\tudelay({r.choice([10, 50, 100, 250])});"
        yield f"\twhile (!(readl({p}_STAT) & BIT({r.randint(0, 15)})))"
        yield "\t\tcpu_relax();"
        yield "}"
        yield ""

    def retry_fn(self):
        r = self.rng
        p = r.choice(SUBSYS)
        yield f"int {p}_{r.choice(VERBS)}(link_t *l)"
        yield "{"
        yield f"\tint tries = {p.upper()}_RETRY;"
        yield ""
        yield "\tdo {"
        yield f"\t\tif (bus_xfer(l, CMD_{r.choice(VERBS).upper()}) == 0)"
        yield "\t\t\treturn 0;"
        yield f"\t\tmsleep({r.choice([2, 5, 10, 20])});"
        yield "\t} while (--tries);"
        yield ""
        yield f"\tpr_err(\"{p}: no ack\\n\");"
        yield "\treturn -ETIMEDOUT;"
        yield "}"
        yield ""

    def switch_fn(self):
        r = self.rng
        yield f"static void {self.name()}(int st)"
        yield "{"
        yield "\tswitch (st) {"
        for _ in range(r.randint(2, 4)):
            yield f"\tcase ST_{r.choice(VERBS).upper()}:"
            yield f"\t\t{self.name()}(NULL);"
            yield "\t\tbreak;"
        yield "\tdefault:"
        yield f"\t\tfault({r.randint(1, 99)});"
        yield "\t}"
        yield "}"
        yield ""

    def crc_fn(self):
        r = self.rng
        yield f"u32 {r.choice(SUBSYS)}_crc(const u8 *p, size_t n)"
        yield "{"
        yield "\tu32 c = ~0u;"
        yield ""
        yield "\twhile (n--) {"
        yield "\t\tc ^= *p++;"
        yield "\t\tfor (int k = 0; k < 8; k++)"
        yield f"\t\t\tc = crc_step(c, 0x{self.h(8)});"
        yield "\t}"
        yield "\treturn ~c;"
        yield "}"
        yield ""

    def program_source(self) -> Iterator[str]:
        """An endless file: a header once, then a shuffled stream of definitions."""
        yield from self.header()
        makers = [self.defines, self.struct, self.loop_fn, self.reg_fn, self.retry_fn,
                  self.switch_fn, self.crc_fn]
        while True:
            yield from self.rng.choice(makers)()

    def next_line(self) -> str:
        if not self.started:
            self.program = self.program_source()
            self.started = True
        return next(self.program).replace("\t", "  ")

    # ------------------------------------------------------------------ activity
    def poke(self, amount: float) -> None:
        """Player did something: dump a chunk of code now, then type fast for a while."""
        self.queue = min(1200.0, self.queue + amount * CHARS_PER_ENERGY)
        self.energy = min(4.0, self.energy + amount)

    def burst(self, n: int) -> None:                    # old API: n lines worth of activity
        self.poke(0.25 * n)

    # ------------------------------------------------------------------ time
    def update(self, now: float) -> None:
        dt = 0.0 if self.last is None else max(0.0, min(0.25, now - self.last))
        self.last = now
        self.energy *= math.exp(-dt * 0.6)                               # calm down over a few s
        target = 1.0 + 6.0 * self.energy
        self.speed += (target - self.speed) * (1 - math.exp(-dt * 4.0))  # eased, no jumps
        self.scroll = max(0.0, self.scroll - dt * max(1.0, self.speed * 0.5) / 0.22)

        dump = min(self.queue, dt * BURST_CPS)
        self.queue -= dump
        chars = dump + dt * self.base_cps * self.speed
        while chars > 0:
            if self.partial is None:
                self.partial, self.typed = self.next_line(), 0.0
            need = max(1.0, len(self.partial)) - self.typed               # a blank line is one beat
            if chars >= need:
                chars -= need
                self.lines.append(self.partial)
                self.partial = None
                self.scroll = 1.0
            else:
                self.typed += chars
                chars = 0

    def visible(self, n: int) -> list[str]:
        out = list(self.lines)
        if self.partial is not None:
            out.append(self.partial[: int(self.typed)])
        return out[-n:]
