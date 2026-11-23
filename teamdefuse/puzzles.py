"""Puzzle logic for the modules handled directly on the Uno Q. Pure Python, no pygame."""
from __future__ import annotations

from dataclasses import dataclass, field

ALLOWED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -.'")


def _norm(s: str) -> str:
    return "".join(c for c in s.upper() if c.isalnum())


@dataclass
class PasswordPuzzle:
    answer: str
    prompt: str = "ENTER OVERRIDE PHRASE"
    show_length: bool = True
    letter_feedback: bool = False
    max_length: int = 24
    lockout: float = 1.5

    buffer: str = ""
    attempts: int = 0
    denied_until: float = 0.0
    feedback: str = ""          # positional feedback after a wrong guess (easy mode)
    solved: bool = False

    @classmethod
    def from_config(cls, cfg) -> "PasswordPuzzle":
        name = cfg.get_path("password.difficulty", "normal")
        prof = cfg.get_path(f"password.profiles.{name}") or {}
        return cls(
            answer=str(prof.get("answer", "KESTREL")),
            prompt=str(prof.get("prompt", "ENTER OVERRIDE PHRASE")),
            show_length=bool(prof.get("show_length", True)),
            letter_feedback=bool(prof.get("letter_feedback", False)),
            max_length=int(cfg.get_path("password.max_length", 24)),
            lockout=float(cfg.get_path("password.attempt_lockout", 1.5)),
        )

    @property
    def target_len(self) -> int:
        return len(_norm(self.answer))

    def accepting(self, now: float) -> bool:
        return not self.solved and now >= self.denied_until

    def type_text(self, text: str, now: float) -> bool:
        if not self.accepting(now):
            return False
        added = False
        for c in text.upper():
            if c in ALLOWED and len(self.buffer) < self.max_length:
                self.buffer += c
                added = True
        return added

    def backspace(self, now: float) -> bool:
        if not self.accepting(now) or not self.buffer:
            return False
        self.buffer = self.buffer[:-1]
        return True

    def submit(self, now: float) -> bool | None:
        """True = granted, False = denied, None = nothing to submit / locked out."""
        if not self.accepting(now) or not self.buffer.strip():
            return None
        guess, target = _norm(self.buffer), _norm(self.answer)
        self.attempts += 1
        if guess == target:
            self.solved = True
            self.feedback = ""
            return True
        if self.letter_feedback:
            self.feedback = "".join(
                t if i < len(guess) and guess[i] == t else "_" for i, t in enumerate(target)
            )
        self.buffer = ""
        self.denied_until = now + self.lockout
        return False

    def force_solve(self) -> None:
        self.solved = True
        self.buffer = self.answer.upper()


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
    key_on: bool = False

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

    def press(self, button: int) -> str | None:
        """Returns 'correct', 'wrong', 'solved' or None (ignored)."""
        q = self.current
        if q is None or not self.key_on or not (0 <= button < len(q.options)):
            return None
        if q.options[button].upper() == q.answer.upper():
            if q.reveal:
                self.revealed.append(q.reveal)
            self.index += 1
            return "solved" if self.solved else "correct"
        self.wrong += 1
        return "wrong"

    def force_solve(self) -> None:
        while not self.solved:
            q = self.questions[self.index]
            if q.reveal:
                self.revealed.append(q.reveal)
            self.index += 1
