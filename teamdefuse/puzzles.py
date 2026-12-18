"""Puzzle logic for the modules handled directly on the Uno Q. Pure Python, no pygame."""
from __future__ import annotations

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

    buffer: str = ""
    attempts: int = 0
    denied_until: float = 0.0
    solved: bool = False
    last_attempt: str = ""
    tried: set = field(default_factory=set)
    repeat_until: float = 0.0        # "ALREADY ATTEMPTED" shown until then
    clue_armed: int | None = None    # a secret was entered: this character (0-based) of the next entry is checked
    secret_until: float = 0.0        # "ANALYSIS PRIMED" shown until then
    clue: tuple | None = None        # (pos, correct) for the last entry
    clue_until: float = 0.0          # the checked entry is shown until then, or until typing starts
    last_check: tuple | None = None  # (pos, correct) of the last counted attempt, for the log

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
        """True = granted, False = denied, "repeat" = a wrong entry already tried (not
        counted), "secret" = a secret word (not counted; one character of the next entry is checked),
        None = nothing to submit / locked out."""
        if not self.accepting(now) or not self.buffer.strip():
            return None
        self.clue = None
        self.last_check = None
        word = self.buffer.strip()
        if word in self.secrets and not self.matches(self.buffer):
            self.last_attempt = self.buffer
            self.buffer = ""
            self.clue_armed = self.secrets.index(word)
            self.secret_until = now + 1.5
            return "secret"
        if self.clue_armed is not None and not self.matches(self.buffer):
            pos, self.clue_armed = self.clue_armed, None
            self.clue = (pos, check_char(word, self.answer.strip(), pos, self.case_sensitive))
            self.clue_until = now + self.clue_seconds
            self.last_check = self.clue
        if self.ignore_repeats and not self.matches(self.buffer) and self.key(self.buffer) in self.tried:
            # Already tried: not counted, not logged, no "ACCESS DENIED" lockout.
            self.last_attempt = self.buffer
            self.buffer = ""
            self.repeat_until = now + min(1.0, self.lockout)
            return "repeat"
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


@dataclass
class CaptchaPuzzle:
    questions: list[CaptchaQuestion]
    buttons: list[str]
    index: int = 0
    revealed: list[str] = field(default_factory=list)
    wrong: int = 0
    selected: int | None = None     # answer picked with a button, confirmed by turning the key

    @classmethod
    def from_config(cls, cfg) -> "CaptchaPuzzle":
        qs = [
            CaptchaQuestion(
                text=str(q["text"]),
                options=[str(o) for o in q["options"]],
                answer=str(q["answer"]),
                reveal=str(q.get("reveal", "")),
            )
            for q in cfg.get_path("captcha.questions", [])
        ]
        return cls(questions=qs, buttons=list(cfg.get_path("captcha.buttons", ["RED", "GREEN"])))

    @property
    def solved(self) -> bool:
        return self.index >= len(self.questions)

    @property
    def current(self) -> CaptchaQuestion | None:
        return None if self.solved else self.questions[self.index]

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
        while not self.solved:
            q = self.questions[self.index]
            if q.reveal:
                self.revealed.append(q.reveal)
            self.index += 1
