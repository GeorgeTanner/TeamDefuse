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
    if name in ("timer_tick_lo", "timer_tick_hi"):   # background bomb tick: alternating pair
        f = 950 if name == "timer_tick_lo" else 1070    # second 1 slightly lower than second 2
        n = int(0.09 * RATE)
        out = []
        for i in range(n):
            env = min(1.0, i / 40) * math.exp(-38 * i / RATE)
            ph = 2 * math.pi * f * i / RATE
            tone = math.sin(ph) + 0.35 * math.sin(2 * ph) + 0.15 * _square(f, i)
            click = rnd.uniform(-1, 1) * math.exp(-700 * i / RATE) * 0.4
            out.append(0.3 * (env * tone + click))
        return out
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
    if name == "suspense":
        return _suspense()
    if name.startswith("evt_cut"):
        return _noise(0.05, 0.6, 60, rnd, 0.8)
    return _tone([1000], 0.04)          # generic event blip


def _suspense() -> list[float]:
    """8 s seamless loop for the final countdown: a pulsing low ostinato, heartbeat, a dark
    swelling pad and a trembling high string. Every pitch is a multiple of 1/8 Hz, so each
    voice repeats exactly over the loop; the filters run twice so they wrap seamlessly."""
    n = RATE * 8
    eighth = n // 32
    tau = 2 * math.pi / RATE
    # bass, one note per eighth (4 bars of 8): Hz, 0 = rest
    D, Eb, F, Cs = 73.375, 77.75, 87.375, 69.25
    bars = [[D] * 8, [D, D, D, D, Eb, Eb, D, D], [D] * 8, [D, D, F, F, Eb, Eb, Cs, Cs]]
    notes = [f for bar in bars for f in bar]
    dry = [0.0] * n
    for k, f in enumerate(notes):
        start = k * eighth
        acc = 0.55 if k % 2 == 0 else 0.4
        for i in range(eighth):
            x = (f * i / RATE) % 1.0
            dry[start + i] = acc * (2 * x - 1) * math.exp(-9 * i / RATE)
    # one-pole low-pass, run twice so the end flows into the start
    bass, y = [0.0] * n, 0.0
    for _ in range(2):
        for i in range(n):
            y += 0.06 * (dry[i] - y)
            bass[i] = y
    # pad: detuned saws D3/A3, then Bb3 (minor 6th) in the second half; slow swell
    pad_dry = [0.0] * n
    for i in range(n):
        t = i / RATE
        third = 233.125 if i >= n // 2 else 220.0
        v = 0.0
        for f in (146.75, 147.0, third - 0.125, third + 0.125):
            v += ((f * t) % 1.0) * 2 - 1
        swell = 0.55 + 0.45 * math.sin(math.pi * t / 4 - math.pi / 2)    # 2 swells per loop
        pad_dry[i] = 0.07 * v * swell
    pad, y = [0.0] * n, 0.0
    for _ in range(2):
        for i in range(n):
            y += 0.03 * (pad_dry[i] - y)
            pad[i] = y
    out = [0.0] * n
    beat = n // 16
    for i in range(n):
        t = i / RATE
        j = i % beat                                     # heartbeat thump on every beat
        thump = 0.55 * math.sin(tau * 52 * j) * math.exp(-22 * j / RATE)
        j2 = (i - beat // 4) % beat                      # ...and its softer echo: lub-dub
        thump += 0.3 * math.sin(tau * 48 * j2) * math.exp(-26 * j2 / RATE)
        string = 0.035 * math.sin(tau * 587.375 * t) * (0.6 + 0.4 * math.sin(tau * 7 * t))
        out[i] = bass[i] + pad[i] + thump + string
    rnd = random.Random(11)                              # ticking 16th-note hats
    sixteenth = n // 64
    for k in range(64):
        vol = 0.12 if k % 4 == 2 else 0.05
        for i in range(int(0.02 * RATE)):
            out[k * sixteenth + i] += vol * rnd.uniform(-1, 1) * math.exp(-250 * i / RATE)
    peak = max(abs(v) for v in out) or 1.0
    return [0.8 * v / peak for v in out]


def to_pcm(samples: list[float], mixer: tuple | None) -> bytes:
    """Raw 16-bit PCM for the mixer as it ACTUALLY runs. The mixer is often already open at
    44.1 kHz (pygame.init() opens it before our pre_init), so the synthesised sounds, made
    at RATE, are resampled; otherwise they would play at double speed, an octave up."""
    freq, _fmt, channels = mixer or (RATE, -16, 2)
    if freq != RATE and samples:
        step = RATE / freq
        n = int(len(samples) / step)
        last = len(samples) - 1
        out = []
        for i in range(n):
            x = i * step
            j = int(x)
            k = j + 1 if j < last else last
            out.append(samples[j] + (samples[k] - samples[j]) * (x - j))
        samples = out
    pcm = array("h")
    for s in samples:
        v = int(max(-1.0, min(1.0, s)) * 32000)
        pcm.extend([v] * channels)
    return pcm.tobytes()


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
                pygame.mixer.set_reserved(3)          # 0 = voice, 1 = ambience, 2 = music
                self.mixer_ok = True
            except Exception as e:  # noqa: BLE001
                log.error("audio unavailable, running silent: %s", e)
        self.voice = Voice(cfg, self.mixer_ok)
        self.sfx_volume = float(cfg.get_path("audio.sfx_volume", 0.7))
        self.amb_volume = float(cfg.get_path("audio.ambience_volume", 0.25))
        self._sfx: dict[str, object] = {}
        self._amb = None
        self.music_enabled = bool(cfg.get_path("audio.music", True))
        self.music_volume = float(cfg.get_path("audio.music_volume", 0.5))
        self._music_name: str | None = None
        self._music_ch = None
        self.now = 0.0
        self.muted = False

    def _load_sfx(self, name: str):
        if name in self._sfx:
            return self._sfx[name]
        import pygame

        path = ASSET_DIR / "sfx" / f"{name}.wav"
        if not path.exists() and (ASSET_DIR / "sfx" / f"{name}.ogg").exists():
            path = ASSET_DIR / "sfx" / f"{name}.ogg"
        snd = None
        try:
            if path.exists():
                snd = pygame.mixer.Sound(str(path))
            else:
                snd = pygame.mixer.Sound(buffer=to_pcm(synth(name), pygame.mixer.get_init()))
        except Exception as e:  # noqa: BLE001
            log.warning("sfx %s failed: %s", name, e)
        self._sfx[name] = snd
        return snd

    def start_ambience(self) -> None:
        if self.mixer_ok and self.music_enabled:
            self._load_sfx("suspense")       # made now (boot screen), not mid-game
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

    def music(self, name: str | None) -> None:
        """Loop background music (fades in), or fade it out with None."""
        if name == self._music_name:
            return
        self._music_name = name
        if not self.mixer_ok:
            return
        import pygame

        ch = self._music_ch = self._music_ch or pygame.mixer.Channel(2)
        if name is None or not self.music_enabled:
            ch.fadeout(2500)
            return
        snd = self._load_sfx(name)
        if snd is not None:
            ch.play(snd, loops=-1, fade_ms=5000)
            ch.set_volume(0.0 if self.muted else self.music_volume)

    def stop_voice(self) -> None:
        self.voice.clear()

    # ---------------------------------------------------------------------------------
    def update(self, now: float) -> None:
        self.now = now
        self.voice.update(now)
        if self._amb is not None:
            target = 0.0 if self.muted else self.amb_volume * (0.4 if self.voice.speaking else 1.0)
            if self._music_name:
                target *= 0.3                    # the music takes over from the hum
            self._amb.set_volume(target)
        if self._music_ch is not None and self._music_name:
            self._music_ch.set_volume(0.0 if self.muted else self.music_volume * (0.6 if self.voice.speaking else 1.0))

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if self.mixer_ok:
            import pygame

            if muted:
                pygame.mixer.Channel(0).set_volume(0)
            else:
                pygame.mixer.Channel(0).set_volume(1)
