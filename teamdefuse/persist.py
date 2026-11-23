"""Crash recovery: the game snapshot is written every few seconds during a session so a
power cut or crash can be resumed from the facilitator console (STANDBY -> [V])."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("persist")


class Snapshots:
    def __init__(self, path: Path, resume_window: float) -> None:
        self.path = path
        self.window = resume_window

    def save(self, data: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"saved_at": time.time(), "game": data}))
            os.replace(tmp, self.path)          # atomic: never leaves a half-written file
        except OSError as e:
            log.warning("snapshot save failed: %s", e)

    def load(self) -> dict | None:
        try:
            d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None
        if time.time() - float(d.get("saved_at", 0)) > self.window:
            return None
        return d.get("game")

    def clear(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass
