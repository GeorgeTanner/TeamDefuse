"""Puzzle logic for the modules handled directly on the Uno Q. Pure Python, no pygame."""
from __future__ import annotations

import random
from dataclasses import dataclass, field

LETTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 -.'!?#@&_")
DIGITS = set("0123456789")


def _norm(s: str) -> str:
    return "".join(c for c in s.upper() if c.isalnum())


def check_char(guess: str, answer: str, pos: int, case_sensitive: bool = True) -> bool:
    """Is character pos (0-based) of guess the same as the answer's?"""
    if pos >= len(guess) or pos >= len(answer):
        return False
    g, a = guess[pos], answer[pos]
    return g == a if case_sensitive else g.upper() == a.upper()


@dataclass
class CodeEntry:
    """A typed code checked on the Uno Q: the password (keyboard) and the radio passcode
    (numpad). Everything needed to work the code out is in the operator manual, so the
    screen gives no help: no length, no letter feedback; just what was typed."""

    answer: str
    prompt: str = "ENTER OVERRIDE PHRASE"
    allowed: frozenset | None = frozenset(LETTERS)   # None = any printable character
    case_sensitive: bool = False     # True: typed exactly as entered, must match exactly
    max_length: int = 24
    lockout: float = 1.5
    ignore_repeats: bool = False     # a wrong entry tried before is not counted again
    secrets: tuple = ()              # typed exactly: word N checks character N of the NEXT entry
    clue_seconds: float = 10.0
    clue_max: int = 3                # wrong: another character is checked, up to this many
    clue_step: float = 1.2           # seconds between revealing each checked character

    buffer: str = ""
    attempts: int = 0
    denied_until: float = 0.0
    solved: bool = False
    last_attempt: str = ""
    tried: set = field(default_factory=set)
    repeat_until: float = 0.0        # repeat_text shown until then
    repeat_text: str = "ALREADY ATTEMPTED"
    secrets_used: set = field(default_factory=set)   # each secret word works once a game
    clue_armed: int | None = None    # a secret was entered: this character (0-based) of the next entry is checked
    secret_until: float = 0.0        # "ANALYSIS PRIMED" shown until then
    clue: tuple | None = None        # ((pos, correct), ...) checked in the last entry, in reveal order
    clue_at: float = 0.0             # when the first one was revealed
    clue_until: float = 0.0          # the checked entry is shown until then, or until typing starts
    last_check: tuple | None = None  # the clue of the last counted attempt, for the log
    known: dict = field(default_factory=dict)   # pos -> {typed char: right?} already revealed by clues
    rng: random.Random = field(default_factory=random.Random, repr=False)

    @classmethod
    def password(cls, cfg) -> "CodeEntry":
        answer = cfg.get_path("password.answer")
        if not answer:  # older configs: [password.profiles.<difficulty>].answer
            name = cfg.get_path("password.difficulty", "normal")
            answer = (cfg.get_path(f"password.profiles.{name}") or {}).get("answer", "KESTREL")
        return cls(
            answer=str(answer),
            prompt=str(cfg.get_path("password.prompt", "ENTER OVERRIDE PHRASE")),
            allowed=None,                     # letters, digits, symbols: anything printable
            max_length=int(cfg.get_path("password.max_length", 10)),
            lockout=float(cfg.get_path("password.attempt_lockout", 1.5)),
            case_sensitive=bool(cfg.get_path("password.case_sensitive", True)),
            ignore_repeats=bool(cfg.get_path("password.ignore_repeats", True)),
            secrets=tuple(str(w) for w in (cfg.get_path("password.secrets", []) or [])),
            clue_seconds=float(cfg.get_path("password.clue_seconds", 10)),
            clue_max=max(1, int(cfg.get_path("password.clue_max", 3))),
            clue_step=float(cfg.get_path("password.clue_step", 1.2)),
        )

    @classmethod
    def radio(cls, cfg) -> "CodeEntry":
        return cls(
            answer=str(cfg.get_path("radio.code", "4719")),
            prompt=str(cfg.get_path("radio.prompt", "ENTER DECRYPTION KEY")),
            allowed=frozenset(DIGITS),
            max_length=int(cfg.get_path("radio.max_length", 5)),
            lockout=float(cfg.get_path("radio.attempt_lockout", 1.5)),
        )

    def accepting(self, now: float) -> bool:
        return not self.solved and now >= self.denied_until and now >= self.repeat_until \
            and now >= self.secret_until

    def clue_showing(self, now: float) -> bool:
        return self.clue is not None and now < self.clue_until

    def clue_shown(self, now: float) -> tuple:
        """The checks revealed so far: one more every clue_step seconds."""
        if not self.clue:
            return ()
        n = 1 + int(max(0.0, now - self.clue_at) / self.clue_step)
        return self.clue[:n]

    def clue_revealing(self, now: float) -> bool:
        """Still stepping through (the last one gets a full step too): wrong ones blink."""
        return bool(self.clue) and now < self.clue_at + len(self.clue) * self.clue_step

    def clue_blink_dark(self, now: float) -> bool:
        """One slow blink per step while revealing: the wrong ones go dark for the middle
        third of each step."""
        if not self.clue_revealing(now):
            return False
        phase = (max(0.0, now - self.clue_at) % self.clue_step) / self.clue_step
        return 1 / 3 <= phase < 2 / 3

    def _char_at(self, word: str, pos: int):
        """The character typed at pos, as answers are compared (None = past the end)."""
        if pos >= len(word):
            return None
        c = word[pos]
        return c if self.case_sensitive else c.upper()

    def _already_known(self, word: str, pos: int) -> bool:
        """An earlier clue already showed whether this character, in this position, is right."""
        return self._char_at(word, pos) in self.known.get(pos, {})

    def learn(self, word: str, checks) -> None:
        """Remember what a clue revealed, so later clues don't spend checks repeating it."""
        for pos, ok in checks or ():
            self.known.setdefault(int(pos), {})[self._char_at(word, int(pos))] = bool(ok)

    def _checks(self, word: str, first: int) -> tuple:
        """Check character first (the one the secret word armed); while wrong, check another
        (random, within the entry where possible), up to clue_max. The extra checks skip any
        character an earlier clue already showed in that position (right or wrong), so a
        revealed character is never shown twice."""
        answer = self.answer.strip()
        checks = [(first, check_char(word, answer, first, self.case_sensitive))]
        while not checks[-1][1] and len(checks) < self.clue_max:
            done = {p for p, _ok in checks}
            fresh = lambda rng_: [i for i in rng_ if i not in done and not self._already_known(word, i)]
            pool = fresh(range(min(len(word), len(answer)))) or fresh(range(len(answer)))
            if not pool:
                break
            p = self.rng.choice(pool)
            checks.append((p, check_char(word, answer, p, self.case_sensitive)))
        return tuple(checks)

    def key(self, guess: str) -> str:
        """What counts as "the same entry" (matches how answers are compared)."""
        return guess.strip() if self.case_sensitive else _norm(guess)

    def type_text(self, text: str, now: float) -> bool:
        if not self.accepting(now):
            return False
        added = False
        self.clue = None                  # typing again puts the clue away
        for c in (text if self.case_sensitive else text.upper()):
            ok = c.isprintable() if self.allowed is None else c in self.allowed
            if ok and len(self.buffer) < self.max_length:
                self.buffer += c
                added = True
        return added

    def backspace(self, now: float) -> bool:
        if not self.accepting(now) or not self.buffer:
            return False
        self.clue = None
        self.buffer = self.buffer[:-1]
        return True

    def submit(self, now: float) -> bool | str | None:
        """True = granted, False = denied, "repeat" = a wrong entry already tried, or a secret
        word already used (not counted), "secret" = a secret word (not counted; one character
        of the next entry is checked), "primed" = a secret word while one is already waiting
        (not used up), None = nothing to submit / locked out."""
        if not self.accepting(now) or not self.buffer.strip():
            return None
        self.clue = None
        self.last_check = None
        word = self.buffer.strip()
        right = self.matches(self.buffer)
        if word in self.secrets and not right:
            self.last_attempt = self.buffer
            self.buffer = ""
            if word in self.secrets_used:
                return self._repeat(now, "ALREADY USED")
            if self.clue_armed is not None:          # one is already waiting: keep this one
                self.secret_until = now + 1.5
                return "primed"
            self.secrets_used.add(word)
            self.clue_armed = self.secrets.index(word)
            self.secret_until = now + 1.5
            return "secret"
        if self.ignore_repeats and not right and self.key(self.buffer) in self.tried:
            # Already tried: not counted, not logged, no "ACCESS DENIED" lockout, and a waiting
            # check stays for the next new entry.
            self.last_attempt = self.buffer
            self.buffer = ""
            return self._repeat(now, "ALREADY ATTEMPTED")
        if self.clue_armed is not None and not right:
            pos, self.clue_armed = self.clue_armed, None
            self.clue = self._checks(word, pos)
            self.learn(word, self.clue)
            self.clue_at = now
            self.clue_until = now + (len(self.clue) - 1) * self.clue_step + self.clue_seconds
            self.last_check = self.clue
        self.attempts += 1
        self.last_attempt = self.buffer
        if self.matches(self.buffer):
            self.solved = True
            self.clue_armed = None
            return True
        self.tried.add(self.key(self.buffer))
        self.buffer = ""
        self.denied_until = now + self.lockout
        return False

    def _repeat(self, now: float, text: str) -> str:
        self.repeat_text = text
        self.repeat_until = now + min(1.0, self.lockout)
        return "repeat"

    def matches(self, guess: str) -> bool:
        if self.case_sensitive:   # exact, letter for letter (outer spaces ignored)
            return guess.strip() == self.answer.strip()
        return _norm(guess) == _norm(self.answer)

    def force_solve(self) -> None:
        self.solved = True
        self.buffer = self.answer if self.case_sensitive else self.answer.upper()


PasswordPuzzle = CodeEntry  # backwards-compatible name


@dataclass
class CaptchaQuestion:
    text: str
    options: list[str]
    answer: str
    reveal: str = ""
    images: list[str] = field(default_factory=list)   # picture question: one picture per button
    image: str = ""                                   # picture question: one picture split into 2x2 squares

    @property
    def pictures(self) -> bool:
        return bool(self.images or self.image)


@dataclass
class CaptchaPuzzle:
    questions: list[CaptchaQuestion]
    buttons: list[str]
    index: int = 0
    revealed: list[str] = field(default_factory=list)
    wrong: int = 0
    selected: int | None = None     # answer picked with a button, confirmed by turning the key
    # Lightboard scan, earned by each correct answer: a 2x2 cursor over the 8x7 lamp grid
    # (positions 0..6 x 0..5, the square's top left lamp). "" | "pick" | "running".
    scan: str = ""
    cursor: list[int] = field(default_factory=lambda: [3, 2])
    scans: list[tuple[int, int, int]] = field(default_factory=list)   # (x, y, correct; -1 unknown)

    SCAN_COLS, SCAN_ROWS = 7, 6
    # Button -> cursor move, in button order RED GREEN BLUE YELLOW
    MOVES = ((-1, 0), (1, 0), (0, -1), (0, 1))

    @classmethod
    def from_config(cls, cfg) -> "CaptchaPuzzle":
        buttons = list(cfg.get_path("captcha.buttons", ["RED", "GREEN"]))
        qs = []
        for q in cfg.get_path("captcha.questions", []):
            images = [str(i) for i in q.get("images", [])]
            image = str(q.get("image", ""))
            # Picture questions answer with the button colour unless options are given.
            n = len(images) if images else 4 if image else 0
            options = [str(o) for o in q.get("options", buttons[:n] if n else [])]
            qs.append(CaptchaQuestion(text=str(q["text"]), options=options, answer=str(q["answer"]),
                                      reveal=str(q.get("reveal", "")), images=images, image=image))
        return cls(questions=qs, buttons=buttons)

    @property
    def solved(self) -> bool:
        return self.index >= len(self.questions)

    @property
    def current(self) -> CaptchaQuestion | None:
        return None if self.solved else self.questions[self.index]

    @property
    def scanning(self) -> bool:
        return bool(self.scan)

    def move(self, button: int) -> bool:
        """Move the scan cursor (only while picking). Returns True if it moved."""
        if self.scan != "pick" or not (0 <= button < len(self.MOVES)):
            return False
        dx, dy = self.MOVES[button]
        x = min(max(self.cursor[0] + dx, 0), self.SCAN_COLS - 1)
        y = min(max(self.cursor[1] + dy, 0), self.SCAN_ROWS - 1)
        moved = [x, y] != self.cursor
        self.cursor = [x, y]
        return moved

    def scan_done(self, correct: int = -1) -> None:
        if self.scan == "running":
            self.scans.append((self.cursor[0], self.cursor[1], correct))
        self.scan = ""

    def select(self, button: int) -> bool:
        q = self.current
        if q is None or not (0 <= button < len(q.options)):
            return False
        self.selected = button
        return True

    def confirm(self) -> str | None:
        """Turning the key: checks the selected answer. Returns 'correct', 'wrong', 'solved',
        or None when nothing is selected."""
        q = self.current
        if q is None or self.selected is None:
            return None
        button, self.selected = self.selected, None
        if q.options[button].upper() == q.answer.upper():
            if q.reveal:
                self.revealed.append(q.reveal)
            self.index += 1
            return "solved" if self.solved else "correct"
        self.wrong += 1
        return "wrong"

    def press(self, button: int) -> str | None:
        """Select and confirm in one go."""
        return self.confirm() if self.select(button) else None

    def force_solve(self) -> None:
        self.selected = None
        self.scan = ""
        while not self.solved:
            q = self.questions[self.index]
            if q.reveal:
                self.revealed.append(q.reveal)
            self.index += 1
