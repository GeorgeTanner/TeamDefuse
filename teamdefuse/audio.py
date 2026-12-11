"""Voice lines (the AI), sound effects and ambience.

Voice lines are defined in config/voice_lines.toml: each trigger has 2-3 variants, each with
an optional audio file (assets/voice/...) and the subtitle text. A variant can carry `tier`
(AI instability 0/1/2): once the AI is less stable, higher-tier variants are preferred.

Missing audio files are not an error: the line is still typed on screen and timed from its
text length, so the game is fully playable before any recording exists.

Sound effects: assets/sfx/<name>.wav if present, otherwise a synthesised placeholder.
"""
from __future__ import annotations

import logging
import math
import random
from array import array
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .config import ASSET_DIR, CONFIG_DIR, load_toml

log = logging.getLogger("audio")

RATE = 22050
PRIORITY = {"low": 0, "normal": 1, "high": 2, "critical": 3}


@dataclass
class Variant:
    text: str
    file: str = ""
    tier: int = 0


@dataclass
class Spoken:
    text: str
    start: float
    duration: float
    trigger: str


class Voice:
    def __init__(self, cfg, mixer_ok: bool, rng: random.Random | None = None) -> None:
        self.cfg = cfg
        self.mixer_ok = mixer_ok
        self.rng = rng or random.Random()
        self.lines: dict[str, list[Variant]] = {}
        self.default_prio: dict[str, str] = {}
        self.last_variant: dict[str, int] = {}
        self.queue: deque[tuple[str, Variant, str]] = deque()
        self.current: Spoken | None = None
        self.transcript: list[Spoken] = []
        self._channel = None
        self._cache: dict[str, object] = {}
        self._warned: set[str] = set()
        self.volume = float(cfg.get_path("audio.voice_volume", 1.0))
        self.fmt = {
            "ai": cfg.get_path("branding.ai_name", "CUSTODIAN"),
            "corp": cfg.get_path("branding.corp", ""),
            "unit": cfg.get_path("branding.unit_name", ""),
        }
        self.load()
        if mixer_ok:
            import pygame

            self._channel = pygame.mixer.Channel(0)

    def load(self, path: Path | None = None) -> None:
        path = path or CONFIG_DIR / "voice_lines.toml"
        data = load_toml(path).get("lines", {})
        for trig, d in data.items():
            self.lines[trig] = [Variant(str(v.get("text", "")), str(v.get("file", "")), int(v.get("tier", 0)))
                                for v in d.get("variants", [])]
            if "priority" in d:
                self.default_prio[trig] = d["priority"]

    def has(self, trigger: str) -> bool:
        return bool(self.lines.get(trigger))

    def _pick(self, trigger: str, tier: int) -> Variant | None:
        vs = self.lines.get(trigger) or []
        if not vs:
            if trigger not in self._warned:
                self._warned.add(trigger)
                log.info("no voice line for trigger %r", trigger)
            return None
        ok = [i for i, v in enumerate(vs) if v.tier <= tier] or list(range(len(vs)))
        top = max(vs[i].tier for i in ok)
        ok = [i for i in ok if vs[i].tier == top]
        if len(ok) > 1 and self.last_variant.get(trigger) in ok:
            ok.remove(self.last_variant[trigger])
        i = self.rng.choice(ok)
        self.last_variant[trigger] = i
        return vs[i]

    def say(self, trigger: str, priority: str | None, tier: int, now: float) -> bool:
        v = self._pick(trigger, tier)
        if v is None:
            return False
        prio = self.default_prio.get(trigger, priority or "normal")
        p = PRIORITY.get(prio, 1)
        busy = self.current is not None or self.queue
        if p == 0 and busy:
            return False
        if p == 3:
            self.stop()
            self.queue.clear()
            self.queue.append((trigger, v, prio))
        elif p == 2:
            self.queue.appendleft((trigger, v, prio))
        else:
            if len(self.queue) >= 3:      # never build a backlog of stale chatter
                return False
            self.queue.append((trigger, v, prio))
        self.update(now)
        return True

    def stop(self) -> None:
        if self._channel is not None:
            self._channel.stop()
        self.current = None

    def clear(self) -> None:
        self.queue.clear()
        self.stop()

    def _sound(self, file: str):
        if not self.mixer_ok or not file:
            return None
        if file in self._cache:
            return self._cache[file]
        path = ASSET_DIR / "voice" / file
        snd = None
        if path.exists():
            try:
                import pygame

                snd = pygame.mixer.Sound(str(path))
            except Exception as e:  # noqa: BLE001
                log.warning("cannot load %s: %s", path, e)
        elif file not in self._warned:
            self._warned.add(file)
            log.info("voice file missing (subtitle only): %s", path)
        self._cache[file] = snd
        return snd

    def update(self, now: float) -> None:
        if self.current and now >= self.current.start + self.current.duration:
            self.current = None
        if self.current is None and self.queue:
            trigger, v, _ = self.queue.popleft()
            text = v.text.format(**self.fmt) if "{" in v.text else v.text
            snd = self._sound(v.file)
            if snd is not None:
                snd.set_volume(self.volume)
                self._channel.play(snd)
                dur = snd.get_length() + 0.4
            else:
                dur = 1.2 + 0.06 * len(text)
            self.current = Spoken(text, now, dur, trigger)
            self.transcript.append(self.current)
            del self.transcript[:-40]
            log.info("AI [%s]: %s", trigger, text)

    @property
    def speaking(self) -> bool:
        return self.current is not None


# ---------------------------------------------------------------- synthesised placeholder SFX
def _env(i: int, n: int, attack: int = 60, release: float = 0.3) -> float:
    a = min(1.0, i / attack) if attack else 1.0
    r_start = n * (1 - release)
    r = 1.0 if i < r_start else max(0.0, (n - i) / (n - r_start))
    return a * r


def _square(f: float, i: int) -> float:
    return 1.0 if math.sin(2 * math.pi * f * i / RATE) >= 0 else -1.0


def _saw(f: float, i: int) -> float:
    x = (f * i / RATE) % 1.0
    return 2 * x - 1


def _tone(freqs: list[float], each: float, wave=_square, vol: float = 0.3) -> list[float]:
    out: list[float] = []
    for f in freqs:
        n = int(each * RATE)
        out += [vol * wave(f, i) * _env(i, n) for i in range(n)]
    return out


def _noise(seconds: float, vol: float, decay: float, rnd: random.Random, lp: float = 0.2) -> list[float]:
    n = int(seconds * RATE)
    out, y = [], 0.0
    for i in range(n):
        y += lp * (rnd.uniform(-1, 1) - y)
        out.append(vol * y * math.exp(-decay * i / RATE))
    return out


def synth(name: str) -> list[float]:
    rnd = random.Random(name)
    if name == "tick":       # terminal typing click
        return _noise(0.010, 0.22, 400, rnd, 0.9)
    if name == "key":
        return _noise(0.025, 0.5, 120, rnd, 0.6)
    if name in ("timer_beep", "timer_beep_fast"):   # bomb countdown: short, piercing
        n = int((0.07 if name == "timer_beep" else 0.05) * RATE)
        f = 2700 if name == "timer_beep" else 3200
        return [0.3 * math.sin(2 * math.pi * f * i / RATE) * _env(i, n, 40, 0.5) for i in range(n)]
    if name == "blip":
        return _tone([1200], 0.06)
    if name == "progress":
        return _tone([880, 1320], 0.07)
    if name == "solved":
        return _tone([523, 659, 784, 1047], 0.09)
    if name == "error":
        return _tone([140], 0.35, _saw, 0.35)
    if name == "strike":
        n = int(0.7 * RATE)
        return [0.4 * _saw(110, i) * (0.6 + 0.4 * _square(8, i)) * _env(i, n) for i in range(n)]
    if name == "alarm":
        out: list[float] = []
        for _ in range(2):
            n = int(0.6 * RATE)
            ph = 0.0
            for i in range(n):
                f = 600 + 300 * i / n
                ph += 2 * math.pi * f / RATE
                out.append(0.3 * (1 if math.sin(ph) > 0 else -1) * _env(i, n, 200, 0.1))
        return out
    if name == "insert":
        return _noise(0.12, 0.6, 30, rnd, 0.15)
    if name == "clunk":
        n = int(0.25 * RATE)
        return [0.7 * math.sin(2 * math.pi * 55 * i / RATE) * math.exp(-18 * i / RATE) for i in range(n)]
    if name == "win":
        return _tone([392, 523, 659, 784, 1047, 1047], 0.16, vol=0.25)
    if name == "explosion":
        return _noise(2.8, 0.9, 1.4, rnd, 0.05)
    if name == "boot":
        return _tone([220, 330, 440], 0.12, vol=0.2)
    if name == "ambience":
        n = RATE * 4                    # 4 s seamless loop (50 Hz divides evenly)
        hum = [0.12 * math.sin(2 * math.pi * 50 * i / RATE) + 0.05 * math.sin(2 * math.pi * 100 * i / RATE)
               for i in range(n)]
        nz = _noise(4, 0.05, 0, rnd, 0.03)
        return [a + b for a, b in zip(hum, nz)]
    if name.startswith("evt_cut"):
        return _noise(0.05, 0.6, 60, rnd, 0.8)
    return _tone([1000], 0.04)          # generic event blip


class Audio:
    """The game's Announcer: voice + sfx + ambience behind one object."""

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.enabled = bool(cfg.get_path("audio.enabled", True))
        self.mixer_ok = False
        if self.enabled:
            try:
                import pygame

                pygame.mixer.pre_init(RATE, -16, 2, 512)
                pygame.mixer.init()
                pygame.mixer.set_num_channels(12)
                pygame.mixer.set_reserved(2)          # 0 = voice, 1 = ambience
                self.mixer_ok = True
            except Exception as e:  # noqa: BLE001
                log.error("audio unavailable, running silent: %s", e)
        self.voice = Voice(cfg, self.mixer_ok)
        self.sfx_volume = float(cfg.get_path("audio.sfx_volume", 0.7))
        self.amb_volume = float(cfg.get_path("audio.ambience_volume", 0.25))
        self._sfx: dict[str, object] = {}
        self._amb = None
        self.now = 0.0
        self.muted = False

    def _load_sfx(self, name: str):
        if name in self._sfx:
            return self._sfx[name]
        import pygame

        path = ASSET_DIR / "sfx" / f"{name}.wav"
        snd = None
        try:
            if path.exists():
                snd = pygame.mixer.Sound(str(path))
            else:
                samples = synth(name)
                pcm = array("h")
                for s in samples:
                    v = int(max(-1.0, min(1.0, s)) * 32000)
                    pcm.append(v)
                    pcm.append(v)
                snd = pygame.mixer.Sound(buffer=pcm.tobytes())
        except Exception as e:  # noqa: BLE001
            log.warning("sfx %s failed: %s", name, e)
        self._sfx[name] = snd
        return snd

    def start_ambience(self) -> None:
        if not (self.mixer_ok and self.cfg.get_path("audio.ambience", True)):
            return
        import pygame

        snd = self._load_sfx("ambience")
        if snd is not None:
            self._amb = pygame.mixer.Channel(1)
            self._amb.play(snd, loops=-1)
            self._amb.set_volume(self.amb_volume)

    # ---- Announcer interface ------------------------------------------------------
    def say(self, trigger: str, priority: str = "normal", tier: int = 0) -> bool:
        return self.voice.say(trigger, priority, tier, self.now)

    def sfx(self, name: str) -> None:
        if not self.mixer_ok or self.muted:
            return
        snd = self._load_sfx(name)
        if snd is not None:
            snd.set_volume(self.sfx_volume)
            snd.play()

    def stop_voice(self) -> None:
        self.voice.clear()

    # ---------------------------------------------------------------------------------
    def update(self, now: float) -> None:
        self.now = now
        self.voice.update(now)
        if self._amb is not None:
            target = 0.0 if self.muted else self.amb_volume * (0.4 if self.voice.speaking else 1.0)
            self._amb.set_volume(target)

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if self.mixer_ok:
            import pygame

            if muted:
                pygame.mixer.Channel(0).set_volume(0)
            else:
                pygame.mixer.Channel(0).set_volume(1)
