"""System trace: a continuous, methodical stream of random-looking code.

Purely decorative. It never stops: it runs one little "program" after another (a memory
scan with incrementing addresses and a checksum, an assembly routine, a key-schedule loop,
a bus handshake, a block-by-block decrypt...), so it reads like a machine working through
a task rather than random noise. Values are random; the structure is methodical.

Typing is steady and fairly slow; finished lines glide up instead of jumping. Player
activity raises an "energy" level that speeds the typing up, then eases back down.
"""
from __future__ import annotations

import math
import random
from collections import deque
from typing import Iterator

FUNCS = ["decrypt_blk", "auth_chk", "seed_rng", "bus_sync", "mem_map", "crc_scan", "key_xchg",
         "sig_lock", "irq_ack", "core_tmp", "det_arm", "fuse_chk", "link_hs", "buf_flush"]
OPS = ["MOV", "XOR", "AND", "ORR", "LDR", "STR", "CMP", "ADD", "SUB", "LSL"]


class CodeFeed:
    def __init__(self, rng: random.Random | None = None, keep: int = 60, cps: float = 32.0) -> None:
        self.rng = rng or random.Random()
        self.lines: deque[str] = deque(maxlen=keep)
        self.base_cps = cps                 # calm typing speed (characters per second)
        self.energy = 0.0                   # raised by player activity, decays smoothly
        self.speed = 1.0                    # eased speed multiplier
        self.partial: str | None = None
        self.typed = 0.0
        self.pause = 0.0
        self.scroll = 0.0                   # 1 -> 0 while the newest line glides into place
        self.last: float | None = None
        self.clock = 0.0
        self.program: Iterator[str] = iter(())

    # ------------------------------------------------------------------ programs
    def h(self, n: int) -> str:
        return "".join(self.rng.choice("0123456789ABCDEF") for _ in range(n))

    def p_memscan(self):
        r = self.rng
        base = r.randrange(0x100, 0xF00) * 0x10
        rows = r.randint(4, 7)
        yield f">> scan 0x{base:05X}..0x{base + rows * 16:05X}"
        for i in range(rows):
            yield f"  0x{base + i * 16:05X}: " + " ".join(self.h(2) for _ in range(8))
        yield f"  crc32 {self.h(8)} .... ok"

    def p_routine(self):
        r = self.rng
        name = r.choice(FUNCS)
        label = r.randint(10, 99)
        yield f">> {name}:"
        yield f"  PUSH {{R4-R7, LR}}"
        for i in range(r.randint(3, 5)):
            if i == 1:
                yield f"L{label}:"
            op = r.choice(OPS)
            src = f"R{r.randint(0, 7)}" if r.random() < 0.5 else f"#0x{self.h(2)}"
            yield f"  {op:<4} R{r.randint(0, 7)}, {src}"
        yield f"  BNE  L{label}"
        yield "  POP  {R4-R7, PC}"

    def p_keyloop(self):
        r = self.rng
        n = r.randint(4, 7)
        yield f">> for (i = 0; i < {n}; i++)"
        prev = r.randrange(0x10000)
        for i in range(n):
            nxt = (prev * 0x45D9F3B + i) & 0xFFFF
            yield f"  k[{i}] = 0x{prev:04X} ^ 0x{nxt:04X}"
            prev = nxt
        yield f"key schedule ... {n} rounds ok"

    def p_handshake(self):
        r = self.rng
        bus = r.randint(1, 4)
        yield f">> link_hs(bus={bus})"
        seq = r.randrange(0x1000, 0xF000)
        for kind in ("SYN", "ACK", "DAT", "DAT", "ACK"):
            arrow = ">>" if kind in ("SYN", "DAT") else "<<"
            yield f"  {arrow} {kind} seq=0x{seq:04X} {self.h(4)}"
            seq += r.randint(1, 64)
        yield f"  link ok ({r.randint(3, 40)} ms)"

    def p_decrypt(self):
        r = self.rng
        total = r.choice((8, 12, 16))
        start = r.randint(0, total // 2)
        yield f">> decrypt_blk(n={total})"
        for b in range(start, min(total, start + r.randint(3, 6))):
            yield f"  blk {b + 1:02d}/{total} {self.h(8)} ok"

    def p_irq(self):
        r = self.rng
        for _ in range(r.randint(2, 4)):
            self.clock += r.uniform(0.05, 1.5)
            yield f"[{self.clock:9.4f}] irq {r.randint(1, 31)} handled"

    def next_line(self) -> str:
        for _ in range(3):
            try:
                return next(self.program)
            except StopIteration:
                self.program = self.rng.choice((self.p_memscan, self.p_routine, self.p_keyloop,
                                                self.p_handshake, self.p_decrypt, self.p_irq))()
        return f">>> {self.h(16)}"

    # ------------------------------------------------------------------ activity
    def poke(self, amount: float) -> None:
        """Player did something: type faster for a while (eases back down)."""
        self.energy = min(3.0, self.energy + amount)

    def burst(self, n: int) -> None:                    # old API: n lines worth of activity
        self.poke(0.25 * n)

    # ------------------------------------------------------------------ time
    def update(self, now: float) -> None:
        dt = 0.0 if self.last is None else max(0.0, min(0.25, now - self.last))
        self.last = now
        self.energy *= math.exp(-dt * 0.5)                               # calm down over a few s
        target = 1.0 + self.energy
        self.speed += (target - self.speed) * (1 - math.exp(-dt * 3.0))  # no sudden jumps
        self.scroll = max(0.0, self.scroll - dt / 0.22)

        t = dt
        while t > 0:
            if self.pause > 0:
                use = min(t, self.pause)
                self.pause -= use
                t -= use
                continue
            if self.partial is None:
                self.partial, self.typed = self.next_line(), 0.0
            cps = self.base_cps * self.speed
            need = (len(self.partial) - self.typed) / cps
            if t >= need:
                t -= need
                self.lines.append(self.partial)
                self.partial = None
                self.scroll = 1.0
                self.pause = 0.18 / self.speed                           # beat between lines
            else:
                self.typed += t * cps
                t = 0

    def visible(self, n: int) -> list[str]:
        out = list(self.lines)
        if self.partial is not None:
            out.append(self.partial[: int(self.typed)])
        return out[-n:]
