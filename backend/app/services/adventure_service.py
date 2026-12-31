"""
The daily adventure: a short, varied plan for one child that adapts to what they have actually shown.

What it does, in plain words
  - Keeps a mastery estimate per skill (see skills.py). A child works at their "frontier": the first skill in each strand that is
    not yet secure. A skill becomes secure only when mastery is high AND it has been seen enough times; then the next one opens and the
    secure one comes back for spaced reviews (3, 6, 12, 24, 30 days).
  - Each day's plan mixes: a feelings check-in, reading, maths, writing or speaking (alternating), a world-exploring card, and a
    brain-teaser or a kindness scenario (alternating). About 15 minutes.
  - Difficulty follows mastery: easier when it is low, stretch when it is high.
  - Activities are generated once per (skill, level, grade band, variant) and shared by every child; every child sees good, checked
    content and the AI is paid for once. Everything generated passes a content-safety check before anyone sees it.
  - Checked steps (choice, short answer) are marked with no AI where possible; open steps (writing, explaining, "what do you think?")
    are never marked wrong: the buddy praises something specific and asks one more question.
  - Praise is for effort and strategy, not "you're so smart".
"""
from __future__ import annotations

import copy
import json
import logging
import random
import re
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import ai_usage
from app.exceptions import ACIError
from app.models.adventure import ChildSkill, ContentCache, DailyPlan
from app.models.child import Child
from app.services import child_safety, personalise, skills, study_service
from app.services.misconception_library import parse_grade

logger = logging.getLogger(__name__)

BUDDY = {"name": "Pip", "emoji": "\U0001f989"}  # a small owl; original, and the child can rename it later
MOODS = ("happy", "excited", "calm", "tired", "worried", "sad", "angry")
MAX_EXTRAS_PER_DAY = 3
MIN_ITEMS_FOR_STREAK = 3

TYPE_TITLES = {
    "feeling": "How are you feeling?", "reading": "Read and think", "maths": "Number play", "writing": "Write something",
    "speaking": "Say it out loud", "explore": "Explore the world", "fun": "Brain teaser", "kindness": "Kind hearts",
}
TYPE_STRAND = {"reading": "reading", "maths": "maths", "writing": "writing", "speaking": "communication"}

EXPLORE_TOPICS = [
    "How the Nile shaped life in Egypt", "Diwali and other festivals of light", "The Songkran water festival in Thailand",
    "How the Inuit live in the Arctic", "The Great Wall of China", "The layers of the Amazon rainforest", "How bridges stay up",
    "How paper was invented", "Mount Fuji and how volcanoes work", "The monsoon and the farmers who wait for it",
    "Carnival and samba in Brazil", "Why the world has time zones", "The Silk Road and the things people traded",
    "Penguins of Antarctica", "The Maasai and their cattle", "Craftspeople who built the Taj Mahal", "Why the ocean has tides",
    "How a seed becomes a tree", "Origami: art from one folded sheet", "Baobab, the upside-down tree", "The canals of Venice",
    "Kabaddi and other traditional games", "The first Olympic Games in Greece", "The northern lights", "Coral reefs",
    "The first printing press", "How bamboo is used across Asia", "Staying cool in the Sahara", "How tea travelled the world",
    "Navigating by the stars",
]

_BAND_AGE = {"young": "ages 5 to 7: very short sentences, common words", "middle": "ages 8 to 10: clear, friendly, some new words explained",
             "upper": "ages 11 to 14: a little more depth, precise words"}

# ─── dates ───────────────────────────────────────────────────────────────────

LOCAL_OFFSET_MINUTES = 330  # India Standard Time. A day's plan changes at local midnight, not UTC midnight.


def today(now: datetime | None = None) -> date:
    n = now or datetime.now(timezone.utc)
    return (n + timedelta(minutes=LOCAL_OFFSET_MINUTES)).date()


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


# ─── mastery ─────────────────────────────────────────────────────────────────

SECURE_MASTERY = 0.85
SECURE_MIN_SEEN = 3


def mastery_label(m: float) -> str:
    return "getting started" if m < 0.4 else "growing" if m < 0.75 else "strong"


def difficulty_for(mastery: float, observations: int) -> str:
    if observations == 0:
        return "just right"
    return "easier" if mastery < 0.4 else "stretch" if mastery >= 0.8 else "just right"


def update_skill(sk: ChildSkill, score: float, on: date) -> dict:
    """Fold one activity's score into the skill. Returns what changed, for the child's summary."""
    was_secure = sk.secure
    alpha = 0.4 if sk.observations < 3 else 0.25
    sk.mastery = round(sk.mastery + (max(0.0, min(1.0, score)) - sk.mastery) * alpha, 4)
    sk.observations += 1
    sk.last_seen_at = datetime.now(timezone.utc)
    became_secure = False
    if was_secure:  # this was a spaced review
        if score >= 0.8:
            sk.review_gap_days = min(sk.review_gap_days * 2, 30)
        else:
            sk.secure = False  # it has slipped: back to practising it
            sk.mastery = max(0.0, sk.mastery - 0.15)
            sk.review_gap_days = 3
    elif sk.observations >= SECURE_MIN_SEEN and sk.mastery >= SECURE_MASTERY:
        sk.secure, became_secure, sk.review_gap_days = True, True, 3
    sk.next_review_on = on + timedelta(days=sk.review_gap_days) if sk.secure else None
    return {"became_secure": became_secure, "slipped": was_secure and not sk.secure}


async def skill_rows(db: AsyncSession, child_id: uuid.UUID) -> dict[str, ChildSkill]:
    rows = (await db.execute(select(ChildSkill).where(ChildSkill.child_id == child_id))).scalars().all()
    return {r.skill_key: r for r in rows}


def frontier(rows: dict[str, ChildSkill], strand: str, band: str) -> skills.Skill | None:
    """The first skill in the strand that is not yet secure (the last one, stretched, if they are all secure)."""
    ladder = skills.skills_for(strand, band)
    for sk in ladder:
        r = rows.get(sk.key)
        if r is None or not r.secure:
            return sk
    return ladder[-1] if ladder else None


def due_review(rows: dict[str, ChildSkill], strand: str, band: str, on: date) -> skills.Skill | None:
    for sk in skills.skills_for(strand, band):
        r = rows.get(sk.key)
        if r and r.secure and r.next_review_on and r.next_review_on <= on:
            return sk
    return None


# ─── the plan ────────────────────────────────────────────────────────────────

def _item(n: int, type_: str, *, skill: skills.Skill | None = None, topic: str | None = None, difficulty: str = "just right",
          variant: int = 0, band: str = "middle", review: bool = False, flavour: str | None = None, city: str | None = None) -> dict:
    subject = skill.key if skill else (topic or "")
    # The flavour (an interest tag) and, for explore cards only, the city are part of the cache key: a "cricket" activity is made once and
    # shared by every child who likes cricket, and a child never gets content written around another child's place.
    suffix = (f"|f:{flavour}" if flavour else "") + (f"|c:{city.lower()}" if city and type_ == "explore" else "")
    return {
        "flavour": flavour, "city": city if type_ == "explore" else None,
        "id": f"i{n}", "type": type_, "strand": TYPE_STRAND.get(type_), "skill": skill.key if skill else None,
        "skill_label": skill.label if skill else (topic if type_ == "explore" else None), "review": review,
        "difficulty": difficulty, "variant": variant, "content_key": None if type_ == "feeling" else f"{type_}|{subject}|{band}|{difficulty}|v{variant}{suffix}",
        "topic": topic, "status": "todo", "results": {}, "score": None, "stars": 0,
    }


async def build_plan(db: AsyncSession, child: Child, on: date | None = None) -> DailyPlan:
    """Today's plan for this child: the existing one, or a new one chosen from what they have shown so far."""
    on = on or today()
    existing = (await db.execute(select(DailyPlan).where(DailyPlan.child_id == child.id, DailyPlan.day == on))).scalars().first()
    if existing:
        return existing
    band = skills.band_for(parse_grade(child.grade))
    rows = await skill_rows(db, child.id)
    wd, ordinal = on.weekday(), on.toordinal()
    items = [_item(1, "feeling")]

    def pick(strand: str, type_: str, n: int) -> dict:
        sk = due_review(rows, strand, band, on) if ordinal % 2 == 0 else None
        review = sk is not None
        sk = sk or frontier(rows, strand, band)
        r = rows.get(sk.key) if sk else None
        diff = "just right" if review else difficulty_for(r.mastery, r.observations) if r else "just right"
        return _item(n, type_, skill=sk, difficulty=diff, variant=(ordinal + n) % 4, band=band, review=review, flavour=personalise.flavour_for(child.interests, ordinal + n))

    items.append(pick("reading", "reading", 2))
    items.append(pick("maths", "maths", 3))
    items.append(pick("writing", "writing", 4) if wd in (0, 2, 4, 6) else pick("communication", "speaking", 4))
    items.append(_item(5, "explore", topic=EXPLORE_TOPICS[ordinal % len(EXPLORE_TOPICS)], band=band, variant=0,
                       flavour=personalise.flavour_for(child.interests, ordinal + 5), city=child.city))
    items.append(_item(6, "fun" if wd % 2 == 0 else "kindness", variant=(ordinal // 2) % 4, band=band, flavour=personalise.flavour_for(child.interests, ordinal + 6)))
    plan = DailyPlan(child_id=child.id, day=on, items=items, flags=[], stars=0)
    try:
        async with db.begin_nested():
            db.add(plan)
        await db.commit()
    except IntegrityError:  # two requests at once: use the other one
        plan = (await db.execute(select(DailyPlan).where(DailyPlan.child_id == child.id, DailyPlan.day == on))).scalars().first()
    return plan


async def streak_days(db: AsyncSession, child_id: uuid.UUID, on: date) -> int:
    rows = (await db.execute(select(DailyPlan).where(DailyPlan.child_id == child_id, DailyPlan.day <= on).order_by(DailyPlan.day.desc()).limit(60))).scalars().all()
    by_day = {r.day: sum(1 for i in r.items if i["status"] == "done" and i["type"] != "feeling") for r in rows}
    n, d = 0, on
    if by_day.get(d, 0) < MIN_ITEMS_FOR_STREAK:  # today may still be in progress: the streak is the days up to yesterday
        d -= timedelta(days=1)
    while by_day.get(d, 0) >= MIN_ITEMS_FOR_STREAK:
        n += 1
        d -= timedelta(days=1)
    return n


async def plan_view(db: AsyncSession, child: Child, plan: DailyPlan) -> dict:
    done = [i for i in plan.items if i["status"] == "done"]
    return {
        "day": plan.day.isoformat(), "buddy": BUDDY, "mood": plan.mood, "stars": plan.stars,
        "streak": await streak_days(db, child.id, plan.day),
        "done": len(done), "total": len(plan.items),
        "can_add_more": sum(1 for i in plan.items if i["id"].startswith("x")) < MAX_EXTRAS_PER_DAY,
        "items": [
            {"id": i["id"], "type": i["type"], "title": i.get("title") or TYPE_TITLES[i["type"]], "label": i.get("skill_label"),
             "status": i["status"], "stars": i["stars"], "review": bool(i.get("review"))}
            for i in plan.items
        ],
    }


# ─── generating activities ───────────────────────────────────────────────────

_ACTIVITY_PROMPT = """You write ONE short learning activity for a child, as JSON. Output ONLY:
{"title": "<short, friendly>",
 "intro": "<one or two sentences that invite the child in>",
 "passage": "<a short text the child reads, or empty string>",
 "steps": [
   {"prompt": "<what the child is asked>",
    "kind": "choice" | "short" | "reflect",
    "choices": ["<option>", "..."],
    "answers": ["<accepted answer>", "..."],
    "hint": "<a gentle nudge that does not give the answer>",
    "teach": "<one or two sentences explaining the answer, shown after a miss>",
    "rubric": ["<what a good answer shows>", "..."]}
 ],
 "closing": "<one warm sentence that praises effort, not cleverness>"}

RULES
- Write for the stated age. Plain, warm, never babyish. Original content only: no brand names, no characters from films or games.
- "choice": 3 choices, and "answers" holds the one correct choice copied exactly. "short": the answer is a number or a word or two; list 1 to 3 accepted forms.
  "reflect": an open question with no wrong answer (a story idea, an opinion, "what do you think?", explaining a reason); give "rubric" with 1 to 3 short criteria such as "gives a reason".
- 3 or 4 steps in total. Put a "reflect" step LAST that asks the child to give a reason or explain their thinking ("What makes you think that?"). That is how thinking gets practised.
- Everything must be kind, safe and suitable for a child: no violence, fear, romance, politics, religion put down, or anything that shames a child.
- If a "Flavour" line is given, use it only for the setting and the things mentioned. Difficulty, the skill practised and the correct answers stay exactly the same.
- Never use the child's name. Do not ask for personal information (full name, address, school, photos, passwords).
- Facts must be correct. If you are not sure of a fact, do not include it.

BY TYPE
- reading: "passage" is 3 to 6 sentences (shorter for young children), an original mini-story or fact piece. Steps check the stated reading skill. Do not let the passage give away every answer in one sentence.
- maths: no passage. 3 "short" problems that practise the stated skill, easier to harder, then a "reflect" step: "How did you work out the last one?". Numbers must be exactly right.
- writing: no passage. A fun, concrete prompt. 1 "reflect" step that asks the child to write (a sentence, or a few), with a rubric tied to the stated skill, then 1 "reflect" step asking what they would change or add.
- speaking: no passage. The child will SPEAK the answers. 2 "reflect" steps tied to the stated skill (for example retell, explain a reason, ask a question), with rubrics.
- explore: "passage" is a 4 to 6 sentence card about the topic from around the world: respectful, accurate, specific, with one surprising detail. One "choice" step checking something stated in the card, then a "reflect" step ("What do you think...?" or "How is this like where you live?").
- fun: a riddle or brain-teaser. A "choice" or "short" step with a "hint", then a "reflect" step such as "Would you rather...? Why?" or "Can you make up your own?".
- kindness: a short everyday scenario about feelings between friends or family. A "choice" step ("What might they feel?"), then a "reflect" step ("What could you do or say to help?"). Teach noticing feelings and kind choices without lecturing. "teach" must never blame the child."""


def _clean_activity(type_: str, data: dict | None) -> dict | None:
    if not data or not isinstance(data.get("steps"), list):
        return None
    steps = []
    for s in data["steps"][:5]:
        if not isinstance(s, dict) or not str(s.get("prompt") or "").strip():
            continue
        kind = s.get("kind") if s.get("kind") in ("choice", "short", "reflect") else None
        if kind is None:
            continue
        choices = [str(c).strip() for c in (s.get("choices") or []) if str(c).strip()][:4]
        answers = [str(a).strip() for a in (s.get("answers") or []) if str(a).strip()][:3]
        if kind == "choice" and (len(choices) < 2 or not any(a.lower() in {c.lower() for c in choices} for a in answers)):
            continue
        if kind == "short" and not answers:
            continue
        steps.append({
            "prompt": str(s["prompt"]).strip()[:400], "kind": kind, "choices": choices if kind == "choice" else [], "answers": answers if kind != "reflect" else [],
            "hint": str(s.get("hint") or "").strip()[:240], "teach": str(s.get("teach") or "").strip()[:300],
            "rubric": [str(r).strip()[:120] for r in (s.get("rubric") or []) if str(r).strip()][:3] if kind == "reflect" else [],
        })
    passage = str(data.get("passage") or "").strip()[:1200]
    if len(steps) < 2 or (type_ in ("reading", "explore") and len(passage) < 40):
        return None
    if type_ in ("reading", "explore", "fun", "kindness", "maths") and not any(s["kind"] != "reflect" for s in steps):
        return None  # a checked activity with nothing to check
    return {"title": str(data.get("title") or "").strip()[:80], "intro": str(data.get("intro") or "").strip()[:300],
            "passage": passage, "steps": steps, "closing": str(data.get("closing") or "").strip()[:240]}


def _activity_text(a: dict) -> list[str]:
    out = [a["title"], a["intro"], a["passage"], a["closing"]]
    for s in a["steps"]:
        out += [s["prompt"], s["hint"], s["teach"], *s["choices"], *s["answers"], *s["rubric"]]
    return [t for t in out if t]


_REVIEW_PROMPT = """You are a careful fact-checker reviewing a learning activity written for a child. Output ONLY JSON:
{"ok": true | false, "problems": ["<each problem, briefly>"]}
Check EVERY factual statement, every number, and every answer marked correct (the first entry in "answers"; for a choice step, the option listed in "answers").
Flag a problem if: a fact is wrong, outdated, an overgeneralisation a child would learn as fact (for example "many people still live in X" when it is now rare), or stated with more certainty than the evidence allows;
a maths answer is wrong; a riddle's answer does not fit its clues; a choice has TWO defensible correct options; or a passage contradicts a question. Be strict: a child will believe this.
Do not flag style, simplicity, or things a child's text reasonably leaves out. If everything is right, {"ok": true, "problems": []}."""

NEEDS_REVIEW = ("explore", "maths", "fun")  # the types that state facts or have answers that must be exactly right


async def _review(activity: dict, api_key: str) -> list[str]:
    """Problems a fact-checker finds in the activity (empty = fine). Fails closed: if the review cannot run, treat it as a problem."""
    try:
        out = study_service._json(await study_service._chat(
            api_key, _REVIEW_PROMPT, [{"role": "user", "content": json.dumps(activity)[:6000]}], "gpt-4o", 0, timeout=45, purpose="fact_check", max_tokens=400,
        ))
    except Exception as exc:
        logger.warning("fact check failed: %s", exc)
        return ["the fact-check could not run"]
    if out is None:
        return ["the fact-check gave no usable answer"]
    return [] if out.get("ok") is True and not out.get("problems") else [str(p)[:200] for p in (out.get("problems") or ["unspecified problem"])][:5]


async def activity_for(db: AsyncSession, item: dict, band: str, api_key: str) -> dict:
    """The activity for a plan item: from the shared cache, or generated once, checked for safety, and cached."""
    key = item["content_key"]
    hit = (await db.execute(select(ContentCache).where(ContentCache.kind == "activity", ContentCache.key == key))).scalars().first()
    if hit:
        return hit.payload
    if not api_key:
        raise ACIError("AI_UNAVAILABLE", "The AI connection isn't set up, so I can't make new activities yet.", 503)
    type_, skill = item["type"], skills.BY_KEY.get(item["skill"] or "")
    user = (
        f"Type: {type_}\nAge: {_BAND_AGE[band]}\nDifficulty: {item['difficulty']}\n"
        + (f"Skill to practise: {skill.label} ({skill.focus})\n" if skill else "")
        + (f"Topic: {item['topic']}\n" if item.get("topic") else "")
        + personalise.flavour_line(item.get("flavour"))
        + (f"The child lives in {item['city']}. Where a place helps, you may use that city for local examples.\n" if item.get("city") else "")
        + f"Variety seed (use it to make this one different from the others): {item['variant']}-{random.Random(key).randint(100, 999)}"
    )
    cleaned = None
    problems: list[str] = []
    for attempt in (0, 1):
        try:
            note = (f"\nA reviewer found these problems with your last attempt. Fix every one of them: {'; '.join(problems)}" if problems
                    else (f"\nTry a different idea (attempt {attempt + 1})." if attempt else ""))
            data = study_service._json(await study_service._chat(
                api_key, _ACTIVITY_PROMPT, [{"role": "user", "content": user + note}],
                "gpt-4o", 0.7, timeout=60, purpose="make_activity", max_tokens=1600,  # an activity is ~700 tokens: the 400 default cut it off mid-JSON
            ))
        except Exception as exc:
            logger.warning("make_activity failed: %s", exc)
            data = None
        cleaned = _clean_activity(type_, data)
        if cleaned and await child_safety.is_safe(_activity_text(cleaned), api_key):
            problems = await _review(cleaned, api_key) if type_ in NEEDS_REVIEW else []
            if not problems:
                break
            logger.info("activity %s rejected by the fact-check: %s", key, problems)
        cleaned = None
    if cleaned is None:
        raise ACIError("CONTENT_UNAVAILABLE", "I couldn't make a good activity just now. Try another one.", 503)
    try:
        async with db.begin_nested():
            db.add(ContentCache(kind="activity", key=key, payload=cleaned))
        await db.commit()
    except IntegrityError:
        pass
    return cleaned


def activity_view(item: dict, activity: dict) -> dict:
    """What the child's screen gets: the prompts, never the answers, rubrics or reminders."""
    res = item.get("results", {})
    return {
        "id": item["id"], "type": item["type"], "title": activity["title"] or TYPE_TITLES[item["type"]], "intro": activity["intro"],
        "passage": activity["passage"], "closing": activity["closing"], "status": item["status"], "speak": item["type"] == "speaking",
        "steps": [
            {"index": n, "prompt": s["prompt"], "kind": s["kind"], "choices": s["choices"], "done": bool(res.get(str(n), {}).get("done"))}
            for n, s in enumerate(activity["steps"])
        ],
    }


# ─── answering a step ────────────────────────────────────────────────────────

_PRAISE_OK = ("Yes! Nicely done.", "That's right. You kept at it.", "Spot on!", "You've got it.", "Good thinking.")

_REFLECT_PROMPT = """You are a warm, curious buddy for a child. The child answered an open question. Output ONLY JSON:
{"met": [true | false, ...], "praise": "<one sentence naming something SPECIFIC they did well>", "question": "<one curious question that helps them think a little further>"}
RULES
- "met" has one entry per criterion given, in order: did their answer show it? Be generous: this is about effort and a first try.
- Never say they are wrong, never correct spelling or grammar harshly. If a criterion is missing, the question can gently invite it ("Can you tell me why?").
- Praise effort and strategy ("You gave a reason", "You added a colourful word"), not being clever.
- Plain words for the stated age. One sentence each. No emojis. Do not ask for personal information."""


async def _reflect_feedback(text: str, step: dict, band: str, api_key: str) -> dict:
    rubric = step["rubric"] or ["gave an answer in their own words"]
    fallback = {"met": [len(text.split()) >= 3] * len(rubric), "praise": "Thank you for sharing your idea. I liked reading it.",
                "question": "What made you think of that?"}
    if not api_key:
        return fallback
    user = f"Age: {_BAND_AGE[band]}\nThe question: {step['prompt']}\nCriteria: {json.dumps(rubric)}\nThe child's answer: {text[:600]}"
    try:
        out = study_service._json(await study_service._chat(api_key, _REFLECT_PROMPT, [{"role": "user", "content": user}], "gpt-4o-mini", 0.3, timeout=25, purpose="buddy_reply")) or {}
    except Exception as exc:
        logger.warning("reflect feedback failed: %s", exc)
        return fallback
    praise, question = str(out.get("praise") or "").strip()[:240], str(out.get("question") or "").strip()[:240]
    met = [bool(x) for x in (out.get("met") or [])][: len(rubric)]
    met += [False] * (len(rubric) - len(met))
    if not praise or not await child_safety.is_safe([praise, question], api_key):
        return fallback
    return {"met": met, "praise": praise, "question": question}


def _find(plan: DailyPlan, item_id: str) -> tuple[int, dict]:
    for n, it in enumerate(plan.items):
        if it["id"] == item_id:
            return n, it
    raise ACIError("ITEM_NOT_FOUND", "That activity isn't in today's plan.", 404)


def _working_copy(plan: DailyPlan, item_id: str) -> tuple[list, int, dict]:
    """A deep copy of the plan's items to edit. The items live in a JSON column, and SQLAlchemy only saves a change it can SEE:
    editing the loaded objects in place and re-assigning them looks like 'no change', so the answer would silently not be saved."""
    items = copy.deepcopy(plan.items)
    for n, it in enumerate(items):
        if it["id"] == item_id:
            return items, n, it
    raise ACIError("ITEM_NOT_FOUND", "That activity isn't in today's plan.", 404)


async def answer_step(db: AsyncSession, child: Child, plan: DailyPlan, item_id: str, step_index: int, text: str, api_key: str) -> dict:
    items, n, item = _working_copy(plan, item_id)
    if item["status"] == "done":
        raise ACIError("ITEM_DONE", "You've already finished this one.", 409)
    band = skills.band_for(parse_grade(child.grade))
    act = await activity_for(db, item, band, api_key)
    if not (0 <= step_index < len(act["steps"])):
        raise ACIError("STEP_NOT_FOUND", "There's no such question here.", 404)
    step = act["steps"][step_index]
    text = (text or "").strip()
    if not text:
        raise ACIError("EMPTY_ANSWER", "Write or say something first.", 422)
    res = dict(item["results"].get(str(step_index), {"tries": 0}))
    if res.get("done"):
        raise ACIError("STEP_DONE", "You've already answered this one.", 409)
    out: dict
    if step["kind"] == "reflect":
        level = child_safety.concern(text)
        if level:  # a fixed, kind reply; never an AI improvising comfort
            plan.flags = [*plan.flags, {"level": level, "item": item_id, "text": child_safety.parent_note(level, child.name, text), "at": datetime.now(timezone.utc).isoformat()}]
            res.update(done=True, met=[], concern=level)
            out = {"done": True, "kind": "reflect", "feedback": child_safety.CHILD_REPLY, "question": None, "concern": True}
        else:
            fb = await _reflect_feedback(text, step, band, api_key)
            res.update(done=True, met=fb["met"])
            out = {"done": True, "kind": "reflect", "feedback": fb["praise"], "question": fb["question"], "concern": False}
    else:
        correct = await study_service.judge_answer(
            {"question": step["prompt"], "kind": step["kind"], "answers": step["answers"], "choices": step["choices"]}, text, None, api_key
        ) if step["kind"] == "short" else _choice_correct(step, text)
        res["tries"] = res.get("tries", 0) + 1
        if correct:
            res.update(done=True, correct=True)
            out = {"done": True, "kind": step["kind"], "correct": True, "feedback": _PRAISE_OK[(n + step_index + res["tries"]) % len(_PRAISE_OK)]}
        elif res["tries"] >= 2:
            res.update(done=True, correct=False)
            out = {"done": True, "kind": step["kind"], "correct": False, "answer": step["answers"][0], "feedback": step["teach"] or "That one is tricky. Here's the answer, and we'll practise it again soon."}
        else:
            out = {"done": False, "kind": step["kind"], "correct": False, "feedback": "Not quite. Have another go.", "hint": step["hint"] or None}
    item["results"][str(step_index)] = res
    items[n] = item
    plan.items = items
    await db.commit()
    return out


def _choice_correct(step: dict, text: str) -> bool:
    t = text.strip()
    if len(t) == 1 and t.upper() in "ABCD" and "ABCD".index(t.upper()) < len(step["choices"]):
        t = step["choices"][ "ABCD".index(t.upper()) ]
    return any(t.lower() == a.lower() for a in step["answers"])


# ─── finishing an activity ───────────────────────────────────────────────────

def _score(act: dict, item: dict) -> float:
    parts = []
    for n, s in enumerate(act["steps"]):
        r = item["results"].get(str(n), {})
        if s["kind"] in ("choice", "short"):
            parts.append(1.0 if r.get("correct") else 0.0)
        elif r.get("concern"):
            continue  # a worried answer is never scored
        elif s["rubric"] and r.get("met"):
            parts.append(sum(1 for m in r["met"] if m) / max(1, len(s["rubric"])))
        elif r.get("done"):
            parts.append(1.0)
    return round(sum(parts) / len(parts), 3) if parts else 1.0


def _effort_praise(act: dict, item: dict, score: float) -> str:
    retried = any(r.get("tries", 0) >= 2 and r.get("correct") for r in item["results"].values())
    if retried:
        return "You tried again and got it. That is exactly how your brain grows."
    if score >= 0.85:
        return "That went smoothly. You clearly put your mind to it."
    if score >= 0.5:
        return "You gave it a real go. Every try makes the next one easier."
    return "That one was tricky, and you stayed with it. We'll practise it again soon."


async def complete_item(db: AsyncSession, child: Child, plan: DailyPlan, item_id: str, api_key: str) -> dict:
    items, n, item = _working_copy(plan, item_id)
    if item["status"] == "done":
        return {"already": True, "stars": item["stars"], "score": item["score"]}
    band = skills.band_for(parse_grade(child.grade))
    act = await activity_for(db, item, band, api_key)
    undone = [s for s, _ in enumerate(act["steps"]) if not item["results"].get(str(s), {}).get("done")]
    if undone:
        raise ACIError("NOT_FINISHED", "There are still questions left in this one.", 409)
    score = _score(act, item)
    stars = 3 if score >= 0.8 else 2 if score >= 0.5 else 1  # effort always earns at least one
    change = None
    if item["skill"] and item["strand"]:
        rows = await skill_rows(db, child.id)
        sk = rows.get(item["skill"])
        if sk is None:
            sk = ChildSkill(child_id=child.id, skill_key=item["skill"], strand=item["strand"], mastery=0.0, observations=0, secure=False, review_gap_days=3)
            db.add(sk)
        change = update_skill(sk, score, plan.day)
    item.update(status="done", score=score, stars=stars, title=act["title"])
    items[n] = item
    plan.items = items
    plan.stars += stars
    await db.commit()
    summary = {"score": score, "stars": stars, "praise": _effort_praise(act, item, score), "closing": act["closing"], "skill": None}
    if item["skill"]:
        rows = await skill_rows(db, child.id)
        sk = rows[item["skill"]]
        nxt = None
        if change and change["became_secure"]:
            band_ladder = skills.skills_for(item["strand"], band)
            idx = [s.key for s in band_ladder].index(item["skill"])
            nxt = band_ladder[idx + 1].label if idx + 1 < len(band_ladder) else None
        summary["skill"] = {"label": skills.label(item["skill"]), "level": mastery_label(sk.mastery), "secure": sk.secure,
                            "became_secure": bool(change and change["became_secure"]), "next": nxt}
    return summary


# ─── feelings ────────────────────────────────────────────────────────────────

_MOOD_REPLY = {
    "happy": "I'm glad you're feeling happy. Let's make today even better.",
    "excited": "Ooh, excited! Let's put that energy into something fun.",
    "calm": "Calm is a lovely way to learn. Let's begin.",
    "tired": "Thanks for telling me. We'll keep things light today, and it's fine to take a break whenever you need one.",
    "worried": "Thank you for telling me. It's okay to feel worried. We'll go one small step at a time, and you can tell a grown-up how you feel too.",
    "sad": "Thank you for telling me. It's okay to feel sad. We'll take it gently today, and a grown-up would love to hear about it if you want to talk.",
    "angry": "Thank you for telling me. Feeling angry is okay. Let's take a slow breath together, then do something small.",
}


async def set_mood(db: AsyncSession, child: Child, plan: DailyPlan, mood: str) -> dict:
    if mood not in MOODS:
        raise ACIError("BAD_MOOD", "Pick one of the faces.", 422)
    plan.mood = mood
    items = [dict(i) for i in plan.items]
    for i in items:
        if i["type"] == "feeling" and i["status"] != "done":
            i.update(status="done", stars=1, score=1.0)
            plan.stars += 1
    plan.items = items
    heavy = ("worried", "sad", "angry")
    if mood in heavy:  # the same heavy mood three days running is worth a parent's attention
        prev = (await db.execute(select(DailyPlan).where(DailyPlan.child_id == child.id, DailyPlan.day < plan.day).order_by(DailyPlan.day.desc()).limit(2))).scalars().all()
        if len(prev) == 2 and all(p.mood in heavy for p in prev) and not any(f.get("level") == "mood" for f in plan.flags):
            plan.flags = [*plan.flags, {"level": "mood", "item": "i1", "at": datetime.now(timezone.utc).isoformat(),
                                        "text": f"{child.name} has picked a heavy feeling (worried, sad or angry) three days in a row. A gentle chat may help."}]
    await db.commit()
    return {"mood": mood, "feedback": _MOOD_REPLY[mood]}


# ─── extras ──────────────────────────────────────────────────────────────────

async def add_extra(db: AsyncSession, child: Child, plan: DailyPlan, type_: str) -> dict:
    if type_ not in ("explore", "fun", "kindness"):
        raise ACIError("BAD_TYPE", "You can add an explore, brain-teaser or kindness activity.", 422)
    extras = [i for i in plan.items if i["id"].startswith("x")]
    if len(extras) >= MAX_EXTRAS_PER_DAY:
        raise ACIError("ENOUGH_FOR_TODAY", "That's plenty for today. Great work! Come back tomorrow for more.", 409)
    band = skills.band_for(parse_grade(child.grade))
    seed = plan.day.toordinal() + len(extras) + 7
    used = {i.get("topic") for i in plan.items if i["type"] == "explore"}
    topic = next((t for t in (EXPLORE_TOPICS[(seed + k) % len(EXPLORE_TOPICS)] for k in range(len(EXPLORE_TOPICS))) if t not in used), None) if type_ == "explore" else None
    item = _item(0, type_, topic=topic, variant=(seed % 4) + 4, band=band)  # variants 4+ are the extras' own
    item["id"] = f"x{len(extras) + 1}"
    plan.items = [*plan.items, item]
    await db.commit()
    return {"id": item["id"]}


# ─── the parent's view ───────────────────────────────────────────────────────

async def growth_view(db: AsyncSession, child: Child) -> dict:
    band = skills.band_for(parse_grade(child.grade))
    rows = await skill_rows(db, child.id)
    on = today()
    strands = []
    for strand in skills.STRANDS:
        ladder = skills.skills_for(strand, band)
        front = frontier(rows, strand, band)
        strands.append({
            "strand": strand, "working_on": front.label if front else None,
            "skills": [{"key": s.key, "label": s.label, "mastery": round(rows[s.key].mastery, 2) if s.key in rows else 0.0,
                        "level": mastery_label(rows[s.key].mastery) if s.key in rows else "not started",
                        "secure": bool(rows.get(s.key) and rows[s.key].secure), "seen": rows[s.key].observations if s.key in rows else 0}
                       for s in ladder],
        })
    plans = (await db.execute(select(DailyPlan).where(DailyPlan.child_id == child.id).order_by(DailyPlan.day.desc()).limit(14))).scalars().all()
    from app.models.adventure import FriendChat
    from app.services import friends_service

    chats = (await db.execute(select(FriendChat).where(FriendChat.child_id == child.id).order_by(FriendChat.day.desc()).limit(30))).scalars().all()
    flags = [{**f, "day": p.day.isoformat()} for p in plans for f in p.flags] + [{**f, "day": c.day.isoformat()} for c in chats for f in c.flags]
    flags.sort(key=lambda f: f["day"], reverse=True)
    explored = [i.get("title") or i.get("topic") for p in plans for i in p.items if i["type"] == "explore" and i["status"] == "done"][:8]
    return {
        "band": band, "streak": await streak_days(db, child.id, on), "stars": sum(p.stars for p in plans),
        "strands": strands, "flags": flags[:10], "explored": [e for e in explored if e],
        "moods": [{"day": p.day.isoformat(), "mood": p.mood} for p in reversed(plans) if p.mood],
        "friend_chats": await friends_service.transcripts_for_parent(db, child.id),
        "consent": {"at": child.consent_at.isoformat() if child.consent_at else None, "version": child.consent_version},
    }
