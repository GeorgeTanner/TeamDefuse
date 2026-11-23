"""Exercise the real SerialBus against a fake module board on a pseudo-terminal."""
from __future__ import annotations

import os
import select
import time

import pytest

from teamdefuse.bus import SerialBus
from teamdefuse.config import load_config
from teamdefuse.protocol import cmd

pytest.importorskip("serial")


def read_lines(fd, timeout=1.0):
    out, end = b"", time.monotonic() + timeout
    while time.monotonic() < end:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            out += os.read(fd, 1024)
    return out.decode().splitlines()


def pump(bus, seconds):
    end = time.monotonic() + seconds
    events = []
    while time.monotonic() < end:
        bus.poll(time.monotonic())
        events += bus.drain()
        time.sleep(0.02)
    return events


def test_handshake_commands_and_heartbeat_loss(tmp_path):
    master, slave = os.openpty()
    link = tmp_path / "ttyFAKE0"
    link.symlink_to(os.ttyname(slave))
    cfg = load_config(overrides={"serial": {"port_globs": [str(tmp_path / "ttyFAKE*")],
                                            "heartbeat_timeout": 1.0, "scan_interval": 0.2}})
    bus = SerialBus(cfg)
    try:
        pump(bus, 0.3)
        assert "WHO" in read_lines(master, 0.3)
        assert not bus.online("SIMON")             # nothing trusted before the ID line

        os.write(master, b"noise\xff\nID:SIMON:1.0\n")
        events = pump(bus, 0.4)
        assert [(e.kind, e.module) for e in events] == [("connected", "SIMON")]
        assert bus.online("SIMON")

        bus.send("SIMON", cmd("START", "FULL"))
        assert "CMD:START:FULL" in read_lines(master, 0.3)

        os.write(master, b"PROG:2:12\nHB\n")
        events = pump(bus, 0.3)
        msgs = [str(e.message) for e in events if e.kind == "message"]
        assert msgs == ["PROG:2:12"]              # HB consumed by the bus

        events = pump(bus, 1.5)                    # board goes silent
        assert ("lost", "SIMON") in [(e.kind, e.module) for e in events]
        assert not bus.online("SIMON")
    finally:
        bus.stop()
        os.close(master)
        os.close(slave)


def test_unknown_id_is_ignored(tmp_path):
    master, slave = os.openpty()
    (tmp_path / "ttyFAKE1").symlink_to(os.ttyname(slave))
    cfg = load_config(overrides={"serial": {"port_globs": [str(tmp_path / "ttyFAKE*")], "scan_interval": 0.2}})
    bus = SerialBus(cfg)
    try:
        pump(bus, 0.3)
        os.write(master, b"ID:TOASTER\n")
        events = pump(bus, 0.3)
        assert events == []
    finally:
        bus.stop()
        os.close(master)
        os.close(slave)
