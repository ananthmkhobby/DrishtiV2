"""
The delivery job state machine. All state lives in the database, so any server instance can answer for any child, and every read is a
handful of indexed queries with no model call, which is what keeps it quick when hundreds of children are playing.

  offered --accept--> active --(reach pickup, answer)--> (reach the corner, answer the situation) --(reach the door, answer)--> delivered
     |--decline--> declined       (an offer nobody answers expires after OFFER_TTL_SEC)       active --abandon--> abandoned

The browser says "I have reached stage i"; the server only uses that to decide what to send next. It cannot see where a child stands, so
there is nothing to gain by saying it early, and the questions are never sent before it.
"""
from __future__ import annotations

import hashlib
import math
import random
import uuid
from types import SimpleNamespace
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ACIError
from app.jobs import page_pack, content, missions, quests, templates
from app.learner import model as lmodel
from app.learner import selector as lselector
from app.learner import store as lstore
from app.models.child import Child
from app.models.market import DeliveryJob, MarketOrder
from app.services import adventure_service as adv
from app.services import friends_cast, skills, town
from app.services import market_service as market
from app.services.misconception_library import parse_grade

OFFER_TTL_SEC = 300
DAILY_CAP = 12  # jobs a day: a walk is a good break, not a reason to stay on the tablet
LABEL = "The shops, homes and friends in town are made up for this app. They are not real places or people."
_COUNTED = ("active", "delivered", "abandoned")
MISSION_CHANCE = (0.55, 0.35)  # the chance an offer is a mission: (normally, straight after another mission). The rest are deliveries.
# At the shop the maths is about the order, so only the kinds of question that are about goods: counting, sharing, prices, change, fractions of a tray.
_ABOUT_GOODS = {
    "young": frozenset({"maths.young.count", "maths.young.addsub", "maths.young.share"}),
    "middle": frozenset({"maths.middle.place", "maths.middle.times", "maths.middle.fractions", "maths.middle.words"}),
    "upper": frozenset({"maths.upper.percent", "maths.upper.ratio"}),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _seed(child_id: uuid.UUID, day: date, n: int) -> int:
    return int(hashlib.sha256(f"{child_id}:{day}:{n}:job".encode()).hexdigest()[:7], 16)


def _is_mission(job: DeliveryJob) -> bool:
    return job.template.startswith("m:")


def _is_quest(job: DeliveryJob) -> bool:
    return job.template.startswith("q:")


def _quest_meta(job: DeliveryJob) -> dict:
    return next((s["quest"] for s in job.stages if s.get("quest")), {})


def _kind(job: DeliveryJob):
    """What kind of job this is: a delivery template, a mission or the Street Quest (all have a key, title and emoji)."""
    if _is_quest(job):
        q = _quest_meta(job)
        return SimpleNamespace(key=job.template, title=q.get("title") or "Street Quest", emoji=q.get("emoji") or "\U0001f50e", story=q.get("intro"))
    return missions.BY_KEY[job.template[2:]] if _is_mission(job) else templates.BY_KEY[job.template]


def _visit_places(job: DeliveryJob) -> list[str]:
    return [s["place"] for s in job.stages if s["type"] == "visit"]


def _ends(job: DeliveryJob) -> tuple[str, str]:
    v = _visit_places(job)
    return v[0], v[-1]


def _walk(job: DeliveryJob) -> tuple[float, list[tuple[float, float]]]:
    """How far the whole job is to walk, and the way: from each place to the next, along the streets."""
    v = [p for i, p in enumerate(_visit_places(job)) if i == 0 or p != _visit_places(job)[i - 1]]
    pts: list[tuple[float, float]] = []
    total = 0.0
    for a, b in zip(v, v[1:]):
        total += _length(a, b)
        pts += [p for p in town.route(a, b) if not pts or p != pts[-1]]
    return total, pts or town.route(*_ends(job))


def _length(a: str, b: str) -> float:
    pts = town.route(a, b)
    return sum(math.hypot(x1 - x0, z1 - z0) for (x0, z0), (x1, z1) in zip(pts, pts[1:]))


# ─── planning a job ─────────────────────────────────────────────────────────

def pick_template(interests: list | None, rng: random.Random, last: str | None, learner=None, recent: list[str] | None = None) -> templates.Template:
    """A kind of job. What the child likes, and which subject they tend to enjoy finishing, make a kind more likely; variety does too. Never certain,
    and never the same kind twice in a row."""
    pool = [t for t in templates.TEMPLATES if t.key != last]
    door = {t.key: content.TOPIC_SUBJECT.get(t.topics[0], "life") for t in pool}
    return rng.choices(pool, weights=lselector.template_weights(learner, pool, interests, door, recent or []))[0]


def pick_places(t: templates.Template, grade: int | None, rng: random.Random, level: int, avoid: tuple[str, ...] = ()) -> tuple[str, str]:
    """(pickup, dropoff). A higher level means a longer walk: the nearest third of the possible drop-offs at level 1, the farthest at level 3."""
    pickups = [p.id for p in town.PLACES if p.kind in t.pickup_kinds]
    pickup = rng.choice(pickups)
    drops = [p.id for p in town.PLACES if p.kind in t.drop_kinds and p.id != pickup and p.id not in avoid]
    if "friend" in t.drop_kinds:
        drops += [f"friend:{f.id}" for f in friends_cast.visible_for(grade)]
    drops.sort(key=lambda d: _length(pickup, d))
    third = max(1, len(drops) // 3)
    band = drops[: third] if level <= 1 else drops[third: 2 * third] if level == 2 else drops[2 * third:] or drops[-third:]
    return pickup, rng.choice(band or drops)


def _receiver(place_id: str) -> tuple[str, str]:
    """(who is waiting, their emoji)."""
    if place_id.startswith("friend:"):
        f = friends_cast.BY_ID[place_id.split(":", 1)[1]]
        return f.name, f.emoji
    p = town.BY_ID[place_id]
    return (p.name.split("'")[0] if p.kind == "home" else f"Someone at {p.name}")[:40], p.emoji


def plan_stages(pickup: str, dropoff: str, situation: str) -> list[dict]:
    mid = town.midway(pickup, dropoff)
    return [
        {"i": 0, "type": "visit", "role": "pickup", "place": pickup, "reached": False, "order_id": None},
        {"i": 1, "type": "event", "at": mid, "situation": situation, "reached": False, "answered": False, "choice": None, "score": None},
        {"i": 2, "type": "visit", "role": "dropoff", "place": dropoff, "reached": False, "order_id": None},
    ]


def build_orders(child: Child, job: DeliveryJob, skill_rows: dict, base_seq: int, learner=None) -> list[MarketOrder]:
    """The questions for the two visits: adaptive maths where the order is collected, science or a life skill where it is handed over."""
    rng = random.Random(job.seed)
    t = templates.BY_KEY[job.template]
    band = skills.band_for(parse_grade(child.grade))
    pickup, drop = job.stages[0]["place"], job.stages[2]["place"]
    shop = town.view(pickup)
    # pickup: maths about the order itself, at the child's own level
    theme = {"stall": shop["name"], "emoji": shop["emoji"], "items": [i for i in t.items if i[0] == job.item] or list(t.items)}
    key, level = market.pick(learner, band, skill_rows, rng, None, _ABOUT_GOODS.get(band))
    g = market.generate(key, level, theme, rng, f"{job.seed}:{key}", learner)
    who_first, _ = _receiver(drop)
    text = g["text"].replace("A customer", who_first if town.BY_ID.get(drop) and town.BY_ID[drop].kind == "home" or drop.startswith("friend:") else "The customer")
    a = MarketOrder(id=uuid.uuid4(), child_id=child.id, day=job.day, seq=base_seq, skill_key=key, level=level, stall=f"Pickup · {shop['name']}"[:40], customer=f"Shopkeeper at {shop['name']}"[:40],
                    customer_emoji=shop["emoji"], text=f"Check the order before you take it. {text}"[:600], unit=g["unit"], answer=str(g["answer"]), hint1=g["hint1"], hint2=g["hint2"],
                    explain=g["explain"], subject="maths", job_id=job.id, stage=0,
                    bloom=lmodel.MATHS_BLOOM.get(key), item_key=lstore.item_key(text))
    # the door: science or a life skill, about what is being carried
    topic = templates.topic_for(t, job.item, rng, learner)
    text, options, right, h1, h2, explain, subject = content.pick_question(topic, band, rng, job.item, learner)
    who, emoji = _receiver(drop)
    dv = town.view(drop)
    b = MarketOrder(id=uuid.uuid4(), child_id=child.id, day=job.day, seq=base_seq + 1, skill_key=f"{subject}.{topic}", level=1, stall=f"Delivery · {dv['name']}"[:40], customer=who, customer_emoji=emoji,
                    text=text, unit=None, answer=str(right), hint1=h1, hint2=h2, explain=explain, options=options, subject=subject, job_id=job.id, stage=2,
                    bloom=lmodel.TOPIC_BLOOM.get(topic), item_key=lstore.item_key(text))
    return [a, b]


def pick_mission(learner, band: str, interests: list | None, rng: random.Random, recent: list[str]) -> missions.Mission:
    """Which mission. What the child likes, and topics they are still building or have not met, are likelier; one just done is not."""
    pool = missions.eligible(band)
    liked = set(interests or [])
    weights = []
    for m in pool:
        w = 2.0 if liked & set(m.interests) else 1.0
        if learner is not None:
            f = []
            for t in m.topics:
                sub = t.split(".")[0]
                f.append(1.2 if learner.n(sub, t) == 0 else 1 + 0.4 * (1 - lmodel.sigmoid(learner.theta(sub, t))))
            w *= sum(f) / len(f)
        if f"m:{m.key}" in recent[:3]:
            w *= 0.4
        weights.append(max(0.3, w))
    return rng.choices(pool, weights=weights)[0]


def mission_orders(child: Child, job: DeliveryJob, base_seq: int) -> list[MarketOrder]:
    """The questions of a mission, from its plan: one for every stop and every spot on the street."""
    out = []
    for s in job.stages:
        c = s.get("ch")
        if not c:
            continue
        out.append(MarketOrder(
            id=uuid.uuid4(), child_id=child.id, day=job.day, seq=base_seq + len(out), skill_key=c.get("skill") or f"{c['subject']}.{c['topic']}", level=c["level"],
            stall=(s.get("label") or "")[:40], customer=(s.get("who") or "Someone")[:40], customer_emoji=(s.get("who_emoji") or "💬")[:8],
            text=c["text"], unit=c.get("unit"), answer=str(c["answer"]), hint1=c["hint1"], hint2=c["hint2"], explain=c["explain"], options=c.get("options"),
            subject=c["subject"], job_id=job.id, stage=s["i"], bloom=c.get("bloom"), item_key=lstore.item_key(c["text"])))
    return out


async def _next_seq(db: AsyncSession, child_id: uuid.UUID, day: date) -> int:
    return int((await db.execute(select(func.coalesce(func.max(MarketOrder.seq), -1)).where(MarketOrder.child_id == child_id, MarketOrder.day == day))).scalar_one()) + 1


# ─── reading state ──────────────────────────────────────────────────────────

async def _open_job(db: AsyncSession, child_id: uuid.UUID) -> DeliveryJob | None:
    return (await db.execute(select(DeliveryJob).where(DeliveryJob.child_id == child_id, DeliveryJob.status.in_(("offered", "active"))).order_by(DeliveryJob.created_at.desc()).limit(1))).scalars().first()


async def _orders(db: AsyncSession, job: DeliveryJob) -> dict[int, MarketOrder]:
    rows = (await db.execute(select(MarketOrder).where(MarketOrder.job_id == job.id))).scalars().all()
    return {o.stage: o for o in rows}


def _done(stage: dict, orders: dict[int, MarketOrder]) -> bool:  # visits and spots on the street are done when their question is; an event when it is answered
    if stage["type"] == "event":
        return bool(stage["answered"])
    o = orders.get(stage["i"])
    return o is not None and o.status != "open"


def _current(job: DeliveryJob, orders: dict[int, MarketOrder]) -> int | None:
    return next((s["i"] for s in job.stages if not _done(s, orders)), None)


def view(job: DeliveryJob, orders: dict[int, MarketOrder]) -> dict:
    """The job as the browser sees it. The question and the situation are only included once the child has reached their stage."""
    t = _kind(job)
    cur = _current(job, orders) if job.status == "active" else None
    stages, challenge, situation = [], None, None
    for s in job.stages:
        base = {"i": s["i"], "type": s["type"], "reached": s["reached"], "done": _done(s, orders) if job.status == "active" else job.status == "delivered", "label": s.get("label"),
                "story": s.get("story") if s["reached"] else None}
        if s["type"] in ("visit", "spot"):
            stages.append({**base, "role": s["role"], **({"place": town.view(s["place"])} if s["type"] == "visit" else {"at": s["at"]})})
            if cur == s["i"] and s["reached"] and s["i"] in orders and orders[s["i"]].status == "open":
                challenge = market.order_view(orders[s["i"]])
        else:
            stages.append({**base, "at": s["at"]})
            if cur == s["i"] and s["reached"] and not s["answered"]:
                sit = content.SITUATION_BY_ID[s["situation"]]
                situation = {"title": sit.title, "scene": sit.scene, "options": [o.text for o in _shuffled(sit, job.seed)]}
    pickup, drop = _ends(job)
    length, way = _walk(job)
    questions = sum(1 for s in job.stages if s["type"] in ("visit", "spot"))
    events = sum(1 for s in job.stages if s["type"] == "event")
    return {
        "id": str(job.id), "status": job.status, "template": t.key, "title": t.title, "emoji": t.emoji, "item": job.item, "current": cur, "stages": stages,
        "story": getattr(t, "story", None), "mission": _is_mission(job) or _is_quest(job), "quest": _is_quest(job), "page": (_quest_meta(job).get("page") if _is_quest(job) else None),
        "challenge": challenge, "situation": situation, "route": [[round(x, 2), round(z, 2)] for x, z in way], "steps": int(length),
        "tips_up_to": 1 + 3 * questions + 2 * events + _far(pickup, drop),
        "tip": job.tip,
    }


def _far(pickup: str, drop: str) -> int:
    """A tip for crossing between streets."""
    return 0 if (town.BY_ID.get(pickup) and town.BY_ID.get(drop) and town.BY_ID[pickup].street == town.BY_ID[drop].street) else 1


def _shuffled(sit: content.Situation, seed: int) -> list[content.Option]:
    opts = list(sit.options)
    random.Random(f"{seed}:{sit.id}").shuffle(opts)  # a string seed is stable across processes, unlike hash(): every server instance must agree on the order
    return opts


def _expired(job: DeliveryJob) -> bool:
    return job.status == "offered" and (_now() - _aware(job.created_at)).total_seconds() > OFFER_TTL_SEC


async def state(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    on = on or adv.today()
    job = await _open_job(db, child.id)
    if job is not None and _expired(job):
        job.status = "expired"
        await db.commit()
        job = None
    offer = active = None
    if job is not None:
        orders = await _orders(db, job) if job.status == "active" else {}
        if job.status == "active" and _current(job, orders) is None:
            await _finish(db, job, orders)
            job = None
        elif job.status == "offered":
            offer = view(job, orders)
        else:
            active = view(job, orders)
    rows = (await db.execute(select(DeliveryJob.status, func.count(), func.coalesce(func.sum(DeliveryJob.tip), 0)).where(DeliveryJob.child_id == child.id, DeliveryJob.day == on).group_by(DeliveryJob.status))).all()
    by = {s: (int(n), int(t)) for s, n, t in rows}
    counted = sum(by.get(s, (0, 0))[0] for s in _COUNTED)
    return {
        "label": LABEL, "offer": offer, "active": active,
        "today": {"delivered": by.get("delivered", (0, 0))[0], "tips": by.get("delivered", (0, 0))[1], "cap": DAILY_CAP},
        "can_offer": offer is None and active is None and counted < DAILY_CAP,
        "quest": await _quest_state(db, child, on, offer, active),
    }


async def _quest_state(db: AsyncSession, child: Child, on: date, offer: dict | None, active: dict | None) -> dict:
    """Today's Street Quest and the stamp book: whether it can be started, is on, or is done, and how many stamps and landmarks the child has."""
    quests_done = (await db.execute(select(DeliveryJob).where(DeliveryJob.child_id == child.id, DeliveryJob.template.like("q:%"), DeliveryJob.status == "delivered").order_by(DeliveryJob.finished_at.desc()))).scalars().all()
    stamps = len({j.day for j in quests_done})
    today = next((j for j in quests_done if j.day == on), None)
    unlocked = stamps // quests.PER_LANDMARK
    lm = quests.LANDMARKS
    nxt = lm[unlocked] if unlocked < len(lm) else None
    mine = lambda j: bool(j and j.get("quest"))  # noqa: E731
    status = "done" if today else "active" if mine(active) else "offered" if mine(offer) else "available"
    done = None
    page = None
    if today is not None:
        meta = _quest_meta(today)
        done = {"title": meta.get("title"), "emoji": meta.get("emoji"), "outro": meta.get("outro")}
        page = meta.get("page")
    elif status == "available":  # a page the child scanned lately will be what the mystery is about
        src = await page_pack.page_for(db, child)
        page = {"title": src["title"], "topic": "", "subject": str(src.get("subject") or "")[:20]} if src else None
    else:
        page = (offer or active or {}).get("page")
    return {
        "status": status, "done": done, "page": page, "stamps": stamps, "per_landmark": quests.PER_LANDMARK,
        "landmarks": [{"name": n, "emoji": e, "line": line} for n, e, line in lm[:unlocked]],
        "next": {"name": nxt[0], "emoji": nxt[1], "need": (unlocked + 1) * quests.PER_LANDMARK - stamps} if nxt else None,
    }


async def _finish(db: AsyncSession, job: DeliveryJob, orders: dict[int, MarketOrder]) -> None:
    pickup, drop = _ends(job)
    moments = sum(int(s.get("score") or 0) for s in job.stages if s["type"] == "event")
    job.tip = 1 + sum(o.tip for o in orders.values()) + moments + _far(pickup, drop)  # a little for the job, what the answers earned, how well any moment on the way went, and for crossing between streets
    job.status, job.finished_at = "delivered", _now()
    await db.commit()


# ─── acting on a job ────────────────────────────────────────────────────────

async def offer(db: AsyncSession, child: Child, on: date | None = None) -> dict:
    """The notification: a new order for the child to take or leave. At most one open job at a time."""
    on = on or adv.today()
    st = await state(db, child, on)
    if st["offer"] or st["active"]:
        return st
    if not st["can_offer"]:
        raise ACIError("JOBS_DONE", "You've made all your deliveries for today. The shopkeepers say thank you! Come back tomorrow.", 409)
    n = int((await db.execute(select(func.count()).select_from(DeliveryJob).where(DeliveryJob.child_id == child.id, DeliveryJob.day == on))).scalar_one())
    last = (await db.execute(select(DeliveryJob).where(DeliveryJob.child_id == child.id, DeliveryJob.day == on).order_by(DeliveryJob.created_at.desc()).limit(1))).scalars().first()
    seed = _seed(child.id, on, n)
    rng = random.Random(seed)
    learner = await lstore.load(db, child.id)
    recent = list((await db.execute(select(DeliveryJob.template).where(DeliveryJob.child_id == child.id).order_by(DeliveryJob.created_at.desc()).limit(3))).scalars().all())
    rows = await adv.skill_rows(db, child.id)
    band = skills.band_for(parse_grade(child.grade))
    _, level = market.pick(learner, band, rows, random.Random(seed), None, _ABOUT_GOODS.get(band))
    avoid = tuple(s["place"] for s in last.stages if s["type"] == "visit") if last else ()
    # A delivery carries something from one place to another. A mission is a problem to solve around town. About half and half, and not three of a kind in a row.
    use_mission = bool(missions.eligible(band)) and rng.random() < MISSION_CHANCE[1 if last and _is_mission(last) else 0]
    if use_mission:
        m = pick_mission(learner, band, child.interests, rng, recent)
        db.add(DeliveryJob(child_id=child.id, day=on, template=f"m:{m.key}", status="offered", item=m.what, seed=seed, stages=missions.plan(m, rng, band, level, avoid)))
    else:
        t = pick_template(child.interests, rng, last.template if last else None, learner, recent)
        pickup, drop = pick_places(t, parse_grade(child.grade), rng, level, avoid)
        item = rng.choice(t.items)[0]
        sit = content.pick_situation(band, rng, avoid=next((s["situation"] for s in last.stages if s["type"] == "event"), None) if last else None)
        db.add(DeliveryJob(child_id=child.id, day=on, template=t.key, status="offered", item=item, seed=seed, stages=plan_stages(pickup, drop, sit.id)))
    try:
        await db.commit()
    except IntegrityError:  # another tap or screen offered at the same moment: it is the same child, so use that one
        await db.rollback()
        await db.refresh(child)
    return await state(db, child, on)


async def start_quest(db: AsyncSession, child: Child, api_key: str, on: date | None = None) -> dict:
    """Today's Street Quest, offered like any order: take it or leave it. One a day; an order that was only offered makes way for it."""
    on = on or adv.today()
    st = await state(db, child, on)
    if st["quest"]["status"] == "done":
        raise ACIError("QUEST_DONE", "You have finished today's Street Quest! A new mystery comes tomorrow.", 409)
    if st["quest"]["status"] in ("offered", "active"):
        return st
    if st["active"]:
        raise ACIError("JOB_IN_PROGRESS", "Finish your delivery first, then the mystery will be waiting.", 409)
    if st["offer"]:
        (await db.get(DeliveryJob, uuid.UUID(st["offer"]["id"]))).status = "declined"
        await db.commit()
    elif not st["can_offer"]:
        raise ACIError("JOBS_DONE", "You've done all your jobs for today. The mystery will be here tomorrow.", 409)
    seed = _seed(child.id, on, 99)
    rng = random.Random(seed)
    learner = await lstore.load(db, child.id)
    rows = await adv.skill_rows(db, child.id)
    band = skills.band_for(parse_grade(child.grade))
    recent = list((await db.execute(select(DeliveryJob.template).where(DeliveryJob.child_id == child.id).order_by(DeliveryJob.created_at.desc()).limit(4))).scalars().all())
    _, level = market.pick(learner, band, rows, random.Random(seed), None, _ABOUT_GOODS.get(band))
    theme = quests.pick_theme(rng, child.interests, recent)
    from app.services import friends_service

    # What is the child studying? If a page (or homework) was scanned lately, the whole mystery is about it; if that cannot be done soundly, the usual one.
    source = await page_pack.page_for(db, child)
    pack = await page_pack.make(db, source, api_key) if source else None
    page = page_pack.challenges(pack, rng, level) if pack else None
    lesson = await friends_service.lesson_today(db, child, on)
    about_lesson = await quests.lesson_challenge(db, lesson, api_key, rng) if lesson and not page else None
    places, challenges = quests.draft(theme, rng, band, level, learner, rows, _length, about_lesson, _ABOUT_GOODS.get(band), seed, page=page)
    names = [town.view(p)["name"] for p in places]
    story = await quests.narrate(theme, names, [c.text for c in challenges], api_key)
    meta = {"title": source["title"], "topic": pack["topic"], "subject": pack["subject"]} if page else None
    db.add(DeliveryJob(child_id=child.id, day=on, template=f"q:{theme.key}", status="offered", item=theme.title[:40], seed=seed, stages=quests.assemble(theme, places, challenges, story, meta)))
    try:
        await db.commit()
    except IntegrityError:  # another tap at the same moment offered one: it is the same child
        await db.rollback()
    return await state(db, child, on)


async def _mine(db: AsyncSession, child: Child, job_id: uuid.UUID, status: str) -> DeliveryJob:
    job = await db.get(DeliveryJob, job_id)
    if job is None or job.child_id != child.id:
        raise ACIError("JOB_NOT_FOUND", "I couldn't find that order.", 404)
    if job.status != status:
        raise ACIError("JOB_NOT_" + status.upper(), "That order has already moved on.", 409)
    return job


async def accept(db: AsyncSession, child: Child, job_id: uuid.UUID) -> dict:
    job = await _mine(db, child, job_id, "offered")
    if _expired(job):
        job.status = "expired"
        await db.commit()
        raise ACIError("OFFER_EXPIRED", "That order was taken by someone else. A new one will come.", 409)
    counted = int((await db.execute(select(func.count()).select_from(DeliveryJob).where(DeliveryJob.child_id == child.id, DeliveryJob.day == job.day, DeliveryJob.status.in_(_COUNTED)))).scalar_one())
    if counted >= DAILY_CAP:
        raise ACIError("JOBS_DONE", "You've made all your deliveries for today. Come back tomorrow.", 409)
    rows = await adv.skill_rows(db, child.id)
    seq = await _next_seq(db, child.id, job.day)
    orders = mission_orders(child, job, seq) if _is_mission(job) or _is_quest(job) else build_orders(child, job, rows, seq, await lstore.load(db, child.id))
    job.status, job.accepted_at = "active", _now()
    stages = [dict(s) for s in job.stages]
    for o in orders:
        db.add(o)
        stages[o.stage]["order_id"] = str(o.id)
        stages[o.stage].pop("ch", None)  # the answers now live with the question, and are not kept in the plan
    job.stages = stages
    await db.commit()
    return await state(db, child)


async def decline(db: AsyncSession, child: Child, job_id: uuid.UUID) -> dict:
    job = await _mine(db, child, job_id, "offered")
    job.status = "declined"
    await db.commit()
    return await state(db, child)


async def reach(db: AsyncSession, child: Child, job_id: uuid.UUID, stage: int) -> dict:
    """The child says they are at the place for this stage. Only the stage they are on can be reached, and reaching it twice changes nothing."""
    job = await _mine(db, child, job_id, "active")
    orders = await _orders(db, job)
    if stage != _current(job, orders):
        return await state(db, child)  # not the stage they are on: nothing to unlock
    if not job.stages[stage]["reached"]:
        stages = [dict(s) for s in job.stages]
        stages[stage]["reached"] = True
        job.stages = stages
        shown_order = orders.get(stage)
        if shown_order is not None and shown_order.shown_at is None:
            shown_order.shown_at = _now()  # the question is on the child's screen from the moment they arrive: the clock for how long they take
        await db.commit()
    return await state(db, child)


async def answer_event(db: AsyncSession, child: Child, job_id: uuid.UUID, stage: int, choice: int) -> dict:
    job = await _mine(db, child, job_id, "active")
    orders = await _orders(db, job)
    s = job.stages[stage] if 0 <= stage < len(job.stages) else None
    if s is None or s["type"] != "event" or stage != _current(job, orders) or not s["reached"]:
        raise ACIError("NOT_NOW", "That isn't happening right now.", 409)
    sit = content.SITUATION_BY_ID[s["situation"]]
    opts = _shuffled(sit, job.seed)
    if not 0 <= choice < len(opts):
        raise ACIError("BAD_CHOICE", "Pick one of the choices.", 400)
    picked = opts[choice]
    stages = [dict(x) for x in job.stages]
    stages[stage].update(answered=True, choice=choice, score=picked.score)
    job.stages = stages
    await db.commit()
    best = next(o for o in opts if o.score == 2)
    return {"score": picked.score, "message": picked.feedback, "best": best.text, "lesson": sit.lesson, "skill": sit.skill, "state": await state(db, child)}


async def abandon(db: AsyncSession, child: Child, job_id: uuid.UUID) -> dict:
    """Give a job up. It costs nothing."""
    job = await _mine(db, child, job_id, "active")
    for o in (await _orders(db, job)).values():
        if o.status == "open":
            o.status, o.resolved_at = "skipped", _now()
    job.status, job.finished_at = "abandoned", _now()
    await db.commit()
    return await state(db, child)


async def assert_unlocked(db: AsyncSession, order: MarketOrder) -> None:
    """Called when a job's question is answered or hinted: the child has to be at that stage's place first."""
    job = await db.get(DeliveryJob, order.job_id)
    if job is None or job.status != "active" or not job.stages[order.stage]["reached"]:
        s = job.stages[order.stage] if job is not None else {}
        where = town.view(s["place"])["name"] if s.get("place") else (s.get("label") or "the spot") if job is not None else "the place"
        raise ACIError("NOT_THERE_YET", f"Go to {where} first.", 409)
