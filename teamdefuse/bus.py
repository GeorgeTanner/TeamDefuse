"""Module bus: discovers module boards on USB serial and maps them by announced ID.

Linux can enumerate identical boards in any order, so a port is only trusted once the
board on it has answered WHO with an ID line. Each open port gets a reader thread; all
received lines land in one queue that the main loop drains (no game logic in threads).
"""
from __future__ import annotations

import glob
import logging
import queue
import threading
import time
from dataclasses import dataclass

from . import protocol
from .protocol import Message

log = logging.getLogger("bus")


@dataclass
class BusEvent:
    kind: str            # "connected" | "lost" | "message"
    module: str
    message: Message | None = None


class ModuleBus:
    """Interface shared by the real serial bus and the simulator."""

    def __init__(self) -> None:
        self.events: "queue.Queue[BusEvent]" = queue.Queue()

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def poll(self, now: float) -> None:
        """Called every frame from the main loop (heartbeats, timeouts, rescans)."""

    def send(self, module: str, message: Message) -> bool:
        raise NotImplementedError

    def online(self, module: str) -> bool:
        raise NotImplementedError

    def info(self, module: str) -> str:
        """Short human-readable status for the facilitator console."""
        return ""

    def drain(self) -> list[BusEvent]:
        out = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out


class _Port:
    def __init__(self, path: str, ser) -> None:
        self.path = path
        self.ser = ser
        self.module: str | None = None
        self.fw = ""
        self.opened = time.monotonic()
        self.last_rx = time.monotonic()
        self.last_who = time.monotonic()
        self.alive = True
        self.lock = threading.Lock()

    def write(self, data: bytes) -> bool:
        try:
            with self.lock:
                self.ser.write(data)
            return True
        except Exception as e:  # noqa: BLE001 – any serial failure means the port is gone
            log.warning("%s write failed: %s", self.path, e)
            self.alive = False
            return False


class SerialBus(ModuleBus):
    def __init__(self, cfg) -> None:
        super().__init__()
        import serial  # imported here so the simulator never needs pyserial

        self._serial = serial
        self.baud = int(cfg.get_path("serial.baud", 115200))
        self.globs = list(cfg.get_path("serial.port_globs", ["/dev/ttyACM*"]))
        self.scan_interval = float(cfg.get_path("serial.scan_interval", 2.0))
        self.handshake_timeout = float(cfg.get_path("serial.handshake_timeout", 3.0))
        self.hb_timeout = float(cfg.get_path("serial.heartbeat_timeout", 4.0))
        self.hb_interval = float(cfg.get_path("serial.heartbeat_interval", 1.0))
        self.known = {name for name, m in cfg.get_path("modules", {}).items() if m.get("enabled", True)}
        numpad = str(cfg.get_path("radio.numpad_module", "NUMPAD") or "")
        if numpad:
            self.known.add(numpad.upper())     # the radio keypad (Pico): an input device, not a puzzle
        self.ports: dict[str, _Port] = {}
        self.by_module: dict[str, _Port] = {}
        self._lock = threading.Lock()
        self._next_scan = 0.0
        self._next_hb = 0.0

    # ---- lifecycle -----------------------------------------------------------------
    def stop(self) -> None:
        with self._lock:
            for p in list(self.ports.values()):
                self._close(p)

    def poll(self, now: float) -> None:
        if now >= self._next_scan:
            self._next_scan = now + self.scan_interval
            self._scan()
        with self._lock:
            ports = list(self.ports.values())
        for p in ports:
            if not p.alive:
                self._drop(p, "port closed")
            elif p.module is None:
                # Re-ask once a second during the handshake window; silent devices are then ignored.
                if now - p.opened < self.handshake_timeout * 3 and now - p.last_who >= 1.0:
                    p.last_who = now
                    p.write(protocol.WHO.encode())
            elif p.module and now - p.last_rx > self.hb_timeout:
                self._drop(p, "heartbeat timeout")
        if now >= self._next_hb:
            self._next_hb = now + self.hb_interval
            for p in ports:
                if p.module:
                    p.write(protocol.HB.encode())

    def _scan(self) -> None:
        paths = sorted({p for g in self.globs for p in glob.glob(g)})
        for path in paths:
            if path in self.ports:
                continue
            try:
                ser = self._serial.Serial(path, self.baud, timeout=0.2, write_timeout=0.5)
            except Exception as e:  # noqa: BLE001
                log.debug("cannot open %s: %s", path, e)
                continue
            port = _Port(path, ser)
            with self._lock:
                self.ports[path] = port
            threading.Thread(target=self._reader, args=(port,), daemon=True, name=f"rx {path}").start()
            port.write(protocol.WHO.encode())
            log.info("opened %s, waiting for ID", path)

    # ---- per-port reader thread ----------------------------------------------------
    def _reader(self, port: _Port) -> None:
        buf = b""
        while port.alive:
            try:
                chunk = port.ser.read(256)
            except Exception as e:  # noqa: BLE001
                log.warning("%s read failed: %s", port.path, e)
                port.alive = False
                break
            if not chunk:
                continue
            buf += chunk
            if len(buf) > 4096:  # runaway garbage, keep only the tail
                buf = buf[-512:]
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                m = protocol.parse(line)
                if m is None:
                    continue
                port.last_rx = time.monotonic()
                self._handle(port, m)

    def _handle(self, port: _Port, m: Message) -> None:
        if m.kind == "ID":
            name = m.arg(0).upper()
            if name not in self.known:
                log.warning("%s announced unknown ID %r – ignored", port.path, name)
                return
            with self._lock:
                old = self.by_module.get(name)
                if old is port:
                    return
                if old is not None:
                    log.warning("%s: %s also announced on %s; using newest", name, old.path, port.path)
                    self._close(old)
                    self.ports.pop(old.path, None)
                port.module, port.fw = name, m.arg(1)
                self.by_module[name] = port
            log.info("%s -> %s (fw %s)", port.path, name, port.fw or "?")
            self.events.put(BusEvent("connected", name))
            return
        if port.module is None:
            return  # nothing is trusted before the handshake
        if m.kind == "HB":
            return
        if m.kind == "LOG":
            log.info("[%s] %s", port.module, ":".join(m.args))
            return
        self.events.put(BusEvent("message", port.module, m))

    # ---- helpers ------------------------------------------------------------------
    def _close(self, p: _Port) -> None:
        p.alive = False
        try:
            p.ser.close()
        except Exception:  # noqa: BLE001
            pass

    def _drop(self, p: _Port, why: str) -> None:
        with self._lock:
            self.ports.pop(p.path, None)
            if p.module and self.by_module.get(p.module) is p:
                del self.by_module[p.module]
                self.events.put(BusEvent("lost", p.module))
                log.warning("%s (%s) lost: %s", p.module, p.path, why)
        self._close(p)

    def send(self, module: str, message: Message) -> bool:
        p = self.by_module.get(module)
        if p is None:
            log.debug("send %s to offline %s dropped", message, module)
            return False
        log.debug("-> %s %s", module, message)
        return p.write(message.encode())

    def online(self, module: str) -> bool:
        return module in self.by_module

    def info(self, module: str) -> str:
        p = self.by_module.get(module)
        if not p:
            return "NO CARRIER"
        return f"{p.path} fw{p.fw or '?'} rx {time.monotonic() - p.last_rx:.1f}s"
