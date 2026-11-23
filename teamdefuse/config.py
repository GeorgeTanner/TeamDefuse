"""Configuration loading: config/default.toml, overridden key-by-key by config/local.toml."""
from __future__ import annotations

import copy
import os
try:
    import tomllib                      # Python 3.11+
except ModuleNotFoundError:             # Python 3.8-3.10: same API from the tomli package
    try:
        import tomli as tomllib
    except ModuleNotFoundError as e:
        raise SystemExit(
            "TeamDefuse needs a TOML reader on Python < 3.11:\n"
            "    pip install tomli        (or: sudo apt install python3-tomli)"
        ) from e
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
ASSET_DIR = ROOT / "assets"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Config(dict):
    """A dict with dotted lookup: cfg.get_path("timer.duration", 2700)."""

    def get_path(self, path: str, default: Any = None) -> Any:
        node: Any = self
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def expand(self, path: str, default: str = "") -> Path:
        return Path(os.path.expanduser(str(self.get_path(path, default))))


def load_config(extra: list[Path] | None = None, overrides: dict | None = None) -> Config:
    with open(CONFIG_DIR / "default.toml", "rb") as f:
        data = tomllib.load(f)
    files = [CONFIG_DIR / "local.toml", *(extra or [])]
    for path in files:
        if path.exists():
            with open(path, "rb") as f:
                data = _merge(data, tomllib.load(f))
    if overrides:
        data = _merge(data, overrides)
    return Config(data)


def load_toml(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)
