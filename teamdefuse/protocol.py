"""Line protocol between the Uno Q and module boards.

ASCII, one message per line, '\\n' terminated, fields separated by ':'. 115200 baud.

Module -> Q
    ID:<NAME>[:<fw>]     on connect and in reply to WHO      e.g. ID:SIMON:1.0
    HB                   heartbeat, at least once per second
    STATE:<state>        IDLE | ARMED | ACTIVE | SOLVED      (sent after ARM/ENABLE/RESET)
    PROG:<n>:<total>     progress report                     e.g. PROG:3:7
    SOLVED               module completed
    STRIKE[:<reason>]    player error
    EVT:<name>[:<data>]  anything else worth a sound/line     e.g. EVT:CUT:17
    LOG:<text>           debug text, written to the log only

Q -> module
    WHO                  ask for ID line
    HB                   Q heartbeat (module may go safe if it stops)
    RESET                reboot-equivalent: clear everything, go IDLE
    ARM                  prepare for a new game (IDLE, lamps off, inputs read)
    ENABLE / DISABLE     start / stop accepting player input
    DIFF:<n>             difficulty level
    CMD:<name>[:<arg>]   module specific, e.g. CMD:START:FULL, CMD:START:SHORT, CMD:EJECT, CMD:SOLVE
"""
from __future__ import annotations

from dataclasses import dataclass, field

MAX_LINE = 120


@dataclass(frozen=True)
class Message:
    kind: str
    args: tuple[str, ...] = field(default_factory=tuple)

    def arg(self, i: int, default: str = "") -> str:
        return self.args[i] if i < len(self.args) else default

    def encode(self) -> bytes:
        return (":".join((self.kind, *self.args)) + "\n").encode("ascii", "replace")

    def __str__(self) -> str:
        return ":".join((self.kind, *self.args))


def parse(line: str | bytes) -> Message | None:
    """Parse one line. Returns None for blank or garbage lines (never raises)."""
    if isinstance(line, bytes):
        line = line.decode("ascii", "replace")
    line = line.strip()
    if not line or len(line) > MAX_LINE:
        return None
    if not all(32 <= ord(c) < 127 for c in line):
        return None
    kind, *args = line.split(":")
    kind = kind.strip().upper()
    if not kind:
        return None
    return Message(kind, tuple(a.strip() for a in args))


def msg(kind: str, *args: object) -> Message:
    return Message(kind.upper(), tuple(str(a) for a in args))


# Convenience constructors for Q -> module commands
WHO = msg("WHO")
HB = msg("HB")
RESET = msg("RESET")
ARM = msg("ARM")
ENABLE = msg("ENABLE")
DISABLE = msg("DISABLE")


def cmd(name: str, *args: object) -> Message:
    return msg("CMD", name.upper(), *args)
