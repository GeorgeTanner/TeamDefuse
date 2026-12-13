"""I/O wired straight to the Uno Q: cartridge slots + lock solenoids, compartment latch,
CAPTCHA keyswitch/buttons and the CAPTCHA cartridge ejector.

These live on the Uno Q's STM32 (sketch in mcu/teamdefuse_q_io). The Linux side talks to it
through the Arduino Bridge (RPC via arduino-router). The game only sees the small
`Hardware` interface below, so the simulator and tests never touch the Bridge.

Events delivered to the game (kind, a, b):
    ("slot", index, 1|0)            cartridge inserted / removed
    ("captcha_key", 1|0, 0)         spring-return keyswitch turned / released (only the turn counts)
    ("captcha_button", index, 0)    coloured answer button pressed (index into captcha.buttons)
"""
from __future__ import annotations

import logging
import queue
from dataclasses import dataclass

log = logging.getLogger("hw")


@dataclass
class HwEvent:
    kind: str
    a: int = 0
    b: int = 0


class Hardware:
    def __init__(self, slot_count: int) -> None:
        self.events: "queue.Queue[HwEvent]" = queue.Queue()
        self.slot_count = slot_count

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def poll(self, now: float) -> None: ...

    # outputs
    def set_slot_lock(self, index: int, locked: bool) -> None: ...
    def set_compartment_locked(self, locked: bool) -> None: ...
    def eject(self, module: str) -> None: ...

    # inputs (current state, used at boot / game start)
    def slots_occupied(self) -> list[bool]:
        return [False] * self.slot_count

    def drain(self) -> list[HwEvent]:
        out = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out


# Ejector index on the Uno Q MCU sketch (EJECT_PINS order). Only CAPTCHA by default;
# add a module here and set its config `eject = "local"` to fire its ejector from the Q.
EJECTORS = ["CAPTCHA", "LIGHTBOARD", "RADIO"]


class BridgeHardware(Hardware):
    """Real Uno Q MCU via arduino.app_utils.Bridge.

    NOTE: written against the App Lab Python Bridge API (Bridge.call / Bridge.provide).
    Verify the import path and call signatures against the version installed on your Q.
    """

    def __init__(self, slot_count: int) -> None:
        super().__init__(slot_count)
        from arduino.app_utils import Bridge  # type: ignore[import-not-found]

        self.bridge = Bridge
        self._occupied = [False] * slot_count

    def start(self) -> None:
        # MCU calls Bridge.notify("hw_event", kind, a, b) on every debounced input change.
        self.bridge.provide("hw_event", self._on_event)
        self.refresh()

    def refresh(self) -> None:
        try:
            mask = int(self._call("get_inputs"))
        except Exception as e:  # noqa: BLE001
            log.error("get_inputs failed: %s", e)
            return
        self._occupied = [bool(mask & (1 << i)) for i in range(self.slot_count)]

    def _on_event(self, kind: str, a: int = 0, b: int = 0) -> None:
        kind = str(kind)
        if kind == "slot" and 0 <= int(a) < self.slot_count:
            self._occupied[int(a)] = bool(b)
        self.events.put(HwEvent(kind, int(a), int(b)))

    def _call(self, name: str, *args):
        log.debug("bridge %s%s", name, args)
        return self.bridge.call(name, *args)

    def _safe(self, name: str, *args) -> None:
        try:
            self._call(name, *args)
        except Exception as e:  # noqa: BLE001 – never let an I/O hiccup kill the game
            log.error("bridge %s%s failed: %s", name, args, e)

    def set_slot_lock(self, index: int, locked: bool) -> None:
        self._safe("set_lock", index, int(locked))

    def set_compartment_locked(self, locked: bool) -> None:
        self._safe("compartment", int(locked))

    def eject(self, module: str) -> None:
        if module in EJECTORS:
            self._safe("eject", EJECTORS.index(module))
        else:
            log.error("no local ejector for %s", module)

    def slots_occupied(self) -> list[bool]:
        return list(self._occupied)


class NullHardware(Hardware):
    """Used when the Bridge is unavailable: logs outputs, produces no inputs."""

    def set_slot_lock(self, index: int, locked: bool) -> None:
        log.info("slot %d lock=%s", index, locked)

    def set_compartment_locked(self, locked: bool) -> None:
        log.info("compartment locked=%s", locked)

    def eject(self, module: str) -> None:
        log.info("eject %s", module)
