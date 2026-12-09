"""System trace: random-looking code that types itself out whenever the players do something,
and trickles along slowly on its own in between.

Purely decorative: the lines are generated at random (hex dumps, assembly, function calls,
checksums...) and mean nothing. Each action queues a burst; lines type in character by
character, and a backlog types faster so the panel never lags behind the game.
"""
from __future__ import annotations

import random
from collections import deque

FUNCS = ["decrypt_blk", "auth_chk", "seed_rng", "bus_sync", "mem_map", "crc_scan", "key_xchg",
         "sig_lock", "irq_ack", "core_tmp", "det_arm", "fuse_chk", "link_hs", "buf_flush"]
OPS = ["MOV", "XOR", "AND", "ORR", "LDR", "STR", "CMP", "ADD", "SUB", "LSL"]
RESULTS = ["OK", "ACK", "0x00", "PASS", "SYNC", "DONE"]


class CodeFeed:
    def __init__(self, rng: random.Random | None = None, keep: int = 60,
                 idle_gap: tuple[float, float] = (3.0, 9.0)) -> None:
        self.rng = rng or random.Random()
        self.lines: deque[str] = deque(maxlen=keep)
        self.queue: deque[str] = deque()
        self.partial: str | None = None
        self.typed = 0.0
        self.last: float | None = None
        self.clock = 0.0
        self.idle_gap = idle_gap          # passive trickle: seconds between lines when quiet
        self.next_idle = 0.0

    # ------------------------------------------------------------------ generation
    def h(self, n: int) -> str:
        return "".join(self.rng.choice("0123456789ABCDEF") for _ in range(n))

    def line(self) -> str:
        r, h = self.rng, self.h
        k = r.randrange(9)
        if k == 0:
            return f"0x{h(4)}: " + " ".join(h(2) for _ in range(r.randint(6, 12)))
        if k == 1:
            op = r.choice(OPS)
            return f"  {op:<4}R{r.randint(0, 12)}, " + (f"R{r.randint(0, 12)}" if r.random() < 0.5 else f"#0x{h(r.choice((2, 4)))}")
        if k == 2:
            return f"{r.choice(FUNCS)}(0x{h(4)}, {r.randint(0, 255)}) -> {r.choice(RESULTS)}"
        if k == 3:
            return f"if (k[{r.randint(0, 15)}] ^ 0x{h(2)}) goto L{h(3)};"
        if k == 4:
            return f"CRC32 {h(8)} .... {r.choice(('OK', 'OK', 'VERIFIED'))}"
        if k == 5:
            self.clock += r.uniform(0.01, 2.0)
            return f"[{self.clock:9.4f}] irq {r.randint(1, 31)} handled"
        if k == 6:
            return f">>> {h(16)}"
        if k == 7:
            return f"  BL   0x{h(6)}"
        return f"key[{r.randint(0, 63):02d}] = 0x{h(8)};"

    def burst(self, n: int, passive: bool = False) -> None:
        if not passive:                    # real activity pushes the background trickle back
            self.next_idle = (self.last or 0.0) + self.rng.uniform(*self.idle_gap)
        for _ in range(n):
            self.queue.append(self.line())
        while len(self.queue) > 40:          # never build a huge backlog
            self.queue.popleft()

    # ------------------------------------------------------------------ time
    def update(self, now: float) -> None:
        dt = 0.0 if self.last is None else max(0.0, min(0.25, now - self.last))
        self.last = now
        if self.idle_gap[1] > 0 and not self.busy and now >= self.next_idle:
            if self.next_idle:             # (skip the very first frame)
                self.burst(self.rng.choice((1, 1, 1, 2, 3)), passive=True)
            self.next_idle = now + self.rng.uniform(*self.idle_gap)
        cps = 160.0 * (1 + len(self.queue) / 3)     # backlog types faster
        budget = dt * cps
        while budget > 0:
            if self.partial is None:
                if not self.queue:
                    return
                self.partial, self.typed = self.queue.popleft(), 0.0
            need = len(self.partial) - self.typed
            if budget >= need:
                budget -= need
                self.lines.append(self.partial)
                self.partial = None
            else:
                self.typed += budget
                budget = 0

    @property
    def busy(self) -> bool:
        return self.partial is not None or bool(self.queue)

    def visible(self, n: int) -> list[str]:
        out = list(self.lines)
        if self.partial is not None:
            out.append(self.partial[: int(self.typed)])
        return out[-n:]
