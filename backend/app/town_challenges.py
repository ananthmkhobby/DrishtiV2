"""Little challenges one child can send another in Namma Bengaluru: three quick questions, made by the server, never typed by a child.

Kinds: "maths" (sums, differences, times tables) and "pattern" (what comes next). The giver picks a level; it is capped by the
taker's grade so nobody gets a challenge that is too hard for them. The answers never leave the server until the taker has answered.
"""
import random

KINDS = {"maths": "Maths sprint", "pattern": "What comes next?"}
LEVELS = ("easy", "medium", "hard")
QUESTIONS = 3


def level_cap(grade: str | None) -> str:
    try:
        g = int("".join(ch for ch in (grade or "") if ch.isdigit()) or "0")
    except ValueError:
        g = 0
    return "easy" if g <= 2 else "medium" if g <= 5 else "hard"


def clamp_level(level: str, grade: str | None) -> str:
    return LEVELS[min(LEVELS.index(level), LEVELS.index(level_cap(grade)))]


def make(kind: str, level: str, seed: int) -> list[dict]:
    rnd = random.Random(seed)
    out = []
    for _ in range(QUESTIONS):
        if kind == "maths":
            if level == "easy":
                a, b = rnd.randint(2, 12), rnd.randint(2, 9)
                q, ans = (f"{a} + {b}", a + b) if rnd.random() < 0.5 else (f"{a + b} − {b}", a)
            elif level == "medium":
                a, b = rnd.randint(11, 60), rnd.randint(11, 40)
                q, ans = (f"{a} + {b}", a + b) if rnd.random() < 0.5 else (f"{a + b} − {b}", a)
                if rnd.random() < 0.4:
                    a, b = rnd.randint(3, 9), rnd.randint(3, 9)
                    q, ans = f"{a} × {b}", a * b
            else:
                a, b = rnd.randint(6, 15), rnd.randint(6, 15)
                q, ans = (f"{a} × {b}", a * b) if rnd.random() < 0.6 else (f"{a * b} ÷ {b}", a)
        else:
            start, step = rnd.randint(1, 20), rnd.randint(2, 5 if level != "hard" else 12)
            if level == "hard" and rnd.random() < 0.5:
                seq = [start * 2 ** i for i in range(4)]
                ans = start * 2 ** 4
                q = ", ".join(map(str, seq)) + ", ?"
            else:
                seq = [start + step * i for i in range(4)]
                ans = start + step * 4
                q = ", ".join(map(str, seq)) + ", ?"
        out.append({"q": q, "a": ans})
    return out
