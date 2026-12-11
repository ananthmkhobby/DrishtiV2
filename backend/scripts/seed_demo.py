"""
Build backend/demo.db with sample data so the UI works without an AI key.

    cd backend && python scripts/seed_demo.py

Guardian login: demo@drishti.local / demo-password
Tablet link code: DEMOHOME (valid 7 days, single use; make more from the guardian page)

Re-running resets the data in place with the same IDs, so a running server and signed-in browsers keep working.
Throwaway: delete backend/demo.db, this file and app/demo.py when real AI is configured.
"""
import asyncio
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
DB = BACKEND / "demo.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB}"
sys.path.insert(0, str(BACKEND))

from app.database import _get_engine, _get_session_factory  # noqa: E402
import app.models  # noqa: E402,F401
from app.models.base import Base  # noqa: E402
from app.models.child import Child  # noqa: E402
from app.models.practice_attempt import PracticeAttempt  # noqa: E402
from app.models.practice_question import PracticeQuestion  # noqa: E402
from app.models.practice_station import PracticeStation  # noqa: E402
from app.models.session import Session  # noqa: E402
from app.models.teacher import Teacher  # noqa: E402
from app.security import hash_password, hash_link_code  # noqa: E402
from app.services.misconception_library import seed_library  # noqa: E402

# (text, solution steps, final answer, common mistakes)
MATHS = [
    ("What is 12 + 15? Show your working.", ["12 + 15", "10 + 10 = 20", "2 + 5 = 7", "20 + 7 = 27"], "27", ["Forgets to add the tens"]),
    ("Add 1/2 and 1/3. Show every step.", ["Common denominator is 6", "1/2 = 3/6", "1/3 = 2/6", "3/6 + 2/6 = 5/6"], "5/6", ["Adds the tops and the bottoms: 2/5"]),
    ("A rectangle is 6 cm by 4 cm. Find its area and its perimeter.", ["Area = 6 x 4 = 24", "Perimeter = 2 x (6 + 4) = 20"], "Area 24 cm2, perimeter 20 cm", ["Mixes up area and perimeter"]),
]
ENGLISH = [
    ("Write one sentence using the word 'because'.", ["A full sentence", "Uses 'because' to give a reason"], "e.g. I wore a coat because it was cold.", []),
    ("Spell these words: friend, which, believe.", ["friend", "which", "believe"], "friend, which, believe", ["Writes 'freind' or 'beleive'"]),
]
SCIENCE = [
    ("Name the three states of matter and give one example of each.", ["Solid: ice", "Liquid: water", "Gas: steam"], "Solid, liquid, gas", []),
    ("Why does ice float on water?", ["Ice is less dense than water", "Water expands when it freezes"], "Ice is less dense than liquid water", ["Says ice is lighter in total"]),
]

# More material for testing real handwriting reading. Short answers, so they are easy to write on paper.
MEERA_MATHS = [
    ("What is 3 + 4?", ["3 + 4", "Count on 4 from 3", "7"], "7", []),
    ("What is 8 + 5?", ["8 + 2 = 10", "10 + 3 = 13"], "13", ["Counts on wrongly past ten"]),
    ("What is 10 - 6?", ["10 - 6", "Count back 6 from 10"], "4", []),
    ("What is 9 + 9?", ["9 + 1 = 10", "10 + 8 = 18"], "18", []),
    ("Write the number that comes after 19.", ["After 19 comes 20"], "20", []),
]
MEERA_ENGLISH = [
    ("Write the word for a pet that says 'meow'.", ["cat"], "cat", []),
    ("Spell the yellow fruit that monkeys like.", ["banana"], "banana", ["Writes 'bananna'"]),
    ("Write the names of three animals.", ["Three animal names"], "e.g. cat, dog, cow", []),
    ("Write one sentence about your school.", ["A full sentence", "Starts with a capital letter and ends with a full stop"], "e.g. My school is big.", []),
]
ROHAN_ALGEBRA = [
    ("Solve: x + 5 = 12", ["x = 12 - 5", "x = 7"], "x = 7", ["Adds 5 instead of subtracting"]),
    ("Solve: 3x = 21", ["x = 21 / 3", "x = 7"], "x = 7", ["Subtracts 3 instead of dividing"]),
    ("Solve: 2x + 3 = 11", ["2x = 11 - 3", "2x = 8", "x = 4"], "x = 4", ["Subtracts 3 from one side only"]),
    ("Solve: (x - 4) / 2 = 5", ["x - 4 = 10", "x = 14"], "x = 14", ["Forgets to multiply the right side by 2"]),
    ("Solve: 5x - 7 = 3x + 9", ["5x - 3x = 9 + 7", "2x = 16", "x = 8"], "x = 8", ["Moves a term without changing its sign"]),
]
ROHAN_SCIENCE = [
    ("State Newton's first law of motion in your own words.", ["An object stays at rest or keeps moving at constant velocity", "unless an unbalanced force acts on it"],
     "An object stays at rest or moves at constant velocity unless a net force acts on it", ["Thinks a force is needed to keep an object moving"]),
    ("A 2 kg object is pushed with a force of 10 N. Find its acceleration.", ["F = m a", "a = F / m = 10 / 2", "a = 5 m/s2"], "5 m/s2", ["Multiplies force and mass"]),
    ("Why does a passenger lurch forward when a bus brakes suddenly?", ["The body was moving with the bus", "Inertia keeps the body moving forward as the bus slows"], "Inertia", []),
]
ROHAN_GRAMMAR = [
    ("Rewrite in the past tense: She walks to school.", ["walks becomes walked"], "She walked to school.", []),
    ("Correct the sentence: Me and him goes to the park.", ["He and I", "go (not goes)"], "He and I go to the park.", ["Keeps 'me and him' as the subject"]),
    ("Add the missing punctuation: lets eat grandma", ["Let's (apostrophe)", "comma before Grandma", "full stop"], "Let's eat, Grandma.", ["Leaves out the comma"]),
]
ASHA_FRACTIONS = [
    ("Add 1/4 and 2/4.", ["Same bottom number", "1 + 2 = 3", "3/4"], "3/4", []),
    ("Which is bigger, 3/4 or 2/3? Show how you know.", ["3/4 = 9/12", "2/3 = 8/12", "9/12 is bigger than 8/12"], "3/4", ["Compares only the bottom numbers"]),
    ("Write 0.5 as a fraction.", ["0.5 = 5/10", "= 1/2"], "1/2", []),
    ("What is 1/2 of 18?", ["18 / 2", "9"], "9", []),
    ("Subtract 5/6 - 1/3.", ["1/3 = 2/6", "5/6 - 2/6 = 3/6", "= 1/2"], "1/2", ["Subtracts the tops and the bottoms"]),
]
BEN_TABLES = [
    ("What is 6 x 5?", ["6 x 5 = 30"], "30", []),
    ("What is 7 x 10?", ["7 x 10 = 70"], "70", []),
    ("What is 4 x 2?", ["4 x 2 = 8"], "8", []),
    ("What is 9 x 5?", ["9 x 5 = 45"], "45", []),
]


BEN_SHADOWS_LESSON = """Light travels in straight lines. It cannot bend around things.

When something blocks the light, the light cannot reach the space behind it. That dark space is a shadow.

Try it: shine a torch at your hand. Your hand stops the light, so a hand-shaped shadow appears on the wall.

Move your hand closer to the torch and the shadow gets bigger. Move it away and the shadow gets smaller."""

BEN_SHADOWS = [
    ("Why does your hand make a shadow on the wall?", ["My hand blocks the light", "The light cannot go through my hand"], "The hand blocks the light", ["Thinks the shadow is made of light"]),
    ("Does light bend around a ball? Yes or no, and why?", ["No", "Light travels in straight lines"], "No, light travels in straight lines", []),
    ("You move a toy closer to the torch. What happens to its shadow?", ["The toy blocks more light", "The shadow gets bigger"], "It gets bigger", ["Says the shadow gets smaller"]),
]


def _id(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"drishti-demo/{name}")


def questions(session_id, rows):
    out = []
    for pos, (text, steps, final, mistakes) in enumerate(rows):
        out.append(PracticeQuestion(
            session_id=session_id, position=pos, text=text, status="approved", source="guardian",
            subject="demo", answer_domain="other",
            expected_solution_graph=[{"label": "standard method", "steps": [{"step": x, "description": None} for x in steps]}],
            final_answer={"text": final},
            known_misconceptions=[{"code": f"guardian-{i + 1}", "description": m} for i, m in enumerate(mistakes)],
        ))
    return out


async def main() -> None:
    async with _get_engine().begin() as c:
        # Reset in place (same file, same IDs) so a running server and signed-in browsers keep working.
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    now = datetime.now(timezone.utc)
    async with _get_session_factory()() as db:
        await seed_library(db)
        mum = Teacher(
            id=_id("mum"), name="Mum", email="demo@drishti.local", password_hash=hash_password("demo-password"), is_active=True,
            link_code_hash=hash_link_code("DEMOHOME"), link_code_expires_at=now + timedelta(days=7),
        )
        db.add(mum)
        await db.flush()
        asha = Child(id=_id("asha"), parent_id=mum.id, name="Asha", grade="5", avatar="rocket", reward_minutes=30, reward_label="Drawing app")
        ben = Child(id=_id("ben"), parent_id=mum.id, name="Ben", grade="3", avatar="fox", reward_minutes=20, reward_label="Cartoons", answer_after_tries=3, pin_hash=hash_password("1234"))
        meera = Child(id=_id("meera"), parent_id=mum.id, name="Meera", grade="2", avatar="cat", reward_minutes=15, reward_label="Story time", answer_after_tries=2)
        rohan = Child(id=_id("rohan"), parent_id=mum.id, name="Rohan", grade="8", avatar="robot", reward_minutes=45, reward_label="Football videos", pin_hash=hash_password("2468"))
        db.add_all([asha, ben, meera, rohan])
        await db.flush()

        def hw(title, subject, child, due, rows, lesson=None):
            s = Session(id=_id(title), teacher_id=mum.id, child_id=child.id if child else None, subject=subject, title=title,
                        grade=child.grade if child else "5", status="active", due_on=due,
                        kind="concept" if lesson else "homework", lesson=lesson)
            db.add(s)
            return s, rows

        maths, mr = hw("Maths p.12 - Numbers and shapes", "Maths", asha, date.today() + timedelta(days=1), MATHS)
        english, er = hw("English - spelling and sentences", "English", None, date.today() + timedelta(days=3), ENGLISH)
        science, sr = hw("Science worksheet - matter", "Science", ben, date.today() + timedelta(days=1), SCIENCE)
        today = date.today()
        extra = [
            hw("Counting and adding to 20", "Maths", meera, today + timedelta(days=1), MEERA_MATHS),
            hw("Spell the animals", "English", meera, today + timedelta(days=2), MEERA_ENGLISH),
            hw("Algebra - solving linear equations", "Maths", rohan, today, ROHAN_ALGEBRA),
            hw("Force and motion", "Science", rohan, today + timedelta(days=4), ROHAN_SCIENCE),
            hw("English grammar - tenses and punctuation", "English", rohan, today - timedelta(days=1), ROHAN_GRAMMAR),
            hw("Fractions practice", "Maths", asha, today + timedelta(days=2), ASHA_FRACTIONS),
            hw("Times tables 2, 5 and 10", "Maths", ben, today, BEN_TABLES),
            hw("Learn: what makes a shadow?", "Science", ben, today + timedelta(days=2), BEN_SHADOWS, lesson=BEN_SHADOWS_LESSON),
        ]
        await db.flush()
        qs = {}
        for s, rows in ((maths, mr), (english, er), (science, sr), *extra):
            qs[s.id] = questions(s.id, rows)
            db.add_all(qs[s.id])
        await db.flush()

        # Asha has started Maths: Q1 solved, Q2 a repeated misconception (shows in the guardian summary).
        st = PracticeStation(id=_id("asha-maths-station"), session_id=maths.id, child_id=asha.id, label="Asha", status="idle",
                             active_question_id=qs[maths.id][1].id)
        db.add(st)
        await db.flush()
        steps = lambda n: [{"text": t} for t in ["Write down what is given", "Choose the method", "Work out the first part", "Combine the parts"][:n]]
        db.add(PracticeAttempt(question_id=qs[maths.id][0].id, session_id=maths.id, station_id=st.id, attempt_no=1,
                               status="complete", input_type="image", capture_quality_status="ok",
                               student_state="solved", validation_status="solved", recognized_steps=steps(4),
                               created_at=now - timedelta(hours=3)))
        for i in range(2):
            db.add(PracticeAttempt(question_id=qs[maths.id][1].id, session_id=maths.id, station_id=st.id, attempt_no=i + 1,
                                   status="complete", input_type="image", capture_quality_status="ok",
                                   student_state="misconception", validation_status="conceptual_misconception",
                                   misconception_code="M-FRAC-01", error_step_index=2, recognized_steps=steps(3),
                                   counter_question="Walk me through how you got this step.",
                                   created_at=now - timedelta(hours=2, minutes=-5 * i)))
        # Past homework, so the guardian's Independence report has a week to look at.
        # (days ago, title, subject, child, [(path, misconception code or None) per question])
        def past(days, title, subject, child, plan):
            when = now - timedelta(days=days)
            sess = Session(id=_id(title), teacher_id=mum.id, child_id=child.id, subject=subject, title=title, grade=child.grade,
                           status="completed", due_on=(when + timedelta(days=1)).date(), created_at=when)
            db.add(sess)
            qrows = [(f"{title}: question {i + 1}", ["step one", "step two"], f"answer {i + 1}", []) for i in range(len(plan))]
            qs_ = questions(sess.id, qrows)
            db.add_all(qs_)
            station = PracticeStation(id=_id(title + "-station"), session_id=sess.id, child_id=child.id, label=child.name, status="idle")
            db.add(station)
            return station, qs_, plan, when

        def add_attempts(station, qs_, plan, when):
            t = when
            for q, (path, code) in zip(qs_, plan):
                def att(state, **kw):
                    nonlocal t
                    t += timedelta(minutes=4)
                    db.add(PracticeAttempt(question_id=q.id, session_id=station.session_id, station_id=station.id, status="complete",
                                           input_type="text" if state == "revealed" else "image", capture_quality_status="ok",
                                           student_state=state, created_at=t, **kw))
                bad = dict(validation_status="conceptual_misconception", misconception_code=code)
                if path == "alone":
                    att("solved")
                elif path == "self_fixed":
                    att("misconception", **bad); att("solved")
                elif path == "after_hint":
                    att("misconception", hint_level=1, hint_text="Look at the bottom numbers again.", **bad); att("solved")
                elif path == "answer_shown":
                    att("stuck"); att("stuck"); att("stuck"); att("revealed")

        await db.flush()
        for days, title, subject, child, plan in [
            (2, "Maths p.10 - Fractions", "Maths", asha, [("alone", None), ("self_fixed", "M-FRAC-01"), ("after_hint", "M-FRAC-02"), ("alone", None)]),
            (4, "English - spelling week 3", "English", asha, [("alone", None), ("after_hint", "L-SPELL-01"), ("self_fixed", "L-SPELL-01")]),
            (10, "Maths p.8 - Number sense", "Maths", asha, [("after_hint", "M-FRAC-01"), ("after_hint", "M-NUM-04"), ("self_fixed", "M-FRAC-01"), ("alone", None)]),
            (3, "Science p.3 - Plants", "Science", ben, [("alone", None), ("answer_shown", "S-PLANT-01"), ("after_hint", "S-PLANT-01")]),
            (1, "Counting to 20", "Maths", meera, [("alone", None), ("alone", None), ("after_hint", "M-NUM-01")]),
            (5, "Spell pet words", "English", meera, [("self_fixed", "L-SPELL-01"), ("alone", None), ("alone", None)]),
            (2, "Algebra - one-step equations", "Maths", rohan, [("alone", None), ("self_fixed", "M-ALG-01"), ("after_hint", "M-ALG-01"), ("after_hint", "M-ALG-03")]),
            (6, "Force basics p.20", "Science", rohan, [("alone", None), ("after_hint", "P-FORCE-02"), ("answer_shown", "P-FORCE-02")]),
            (9, "Algebra - balancing", "Maths", rohan, [("after_hint", "M-ALG-01"), ("after_hint", "M-ALG-01"), ("self_fixed", "M-ALG-03")]),
            (4, "Times tables 3 and 4", "Maths", ben, [("alone", None), ("self_fixed", "M-NUM-02"), ("alone", None)]),
        ]:
            row = past(days, title, subject, child, plan)
            await db.flush()  # question ids exist after this
            add_attempts(*row)
        await db.commit()
    print(f"Wrote {DB}")
    print("Guardian: demo@drishti.local / demo-password")
    print("Tablet link code: DEMOHOME   (kids: Asha, Ben [PIN 1234], Meera, Rohan [PIN 2468])")


asyncio.run(main())
