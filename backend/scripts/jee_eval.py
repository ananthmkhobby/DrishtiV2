"""
Try Drishti's checking on JEE-style working and score it: did it read the page, did it call correct work correct, did it catch
the planted mistake, and did it point at the right step?

  .venv/bin/python scripts/jee_eval.py render OUT_DIR            # draw synthetic handwritten pages for every case
  .venv/bin/python scripts/jee_eval.py run OUT_DIR               # grade those pages and print a score table
  .venv/bin/python scripts/jee_eval.py run OUT_DIR real.json     # also grade real photos (see below)

real.json is a list of {"photo": path, "subject": "maths", "index": 2, "steps": ["what the student wrote", ...],
"wrong": 1 or null} (index = the question's position in app/jee_pilot.py PILOT[subject]; steps = what is really on the page).
Real photos of children stay OUT of the repository: keep real.json and the pictures beside them, not in git.

The synthetic pages use handwriting-style FONTS, which are far cleaner than a child's pen. Treat their score as a ceiling:
if the grader fails here it will fail on real pages; passing here does not prove it will pass on real ones.
Costs real AI calls (about five per page).
"""
import asyncio
import json
import random
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import get_settings
from app.jee_pilot import PILOT
from app.models.practice_question import PracticeQuestion
from app.ocr import practice_engine as pe
from app.services import practice_service as ps

sys.path.insert(0, str(Path(__file__).parent))
from jee_cases import CASES  # noqa: E402

FONTS = ["/System/Library/Fonts/MarkerFelt.ttc", "/System/Library/Fonts/Supplemental/ChalkboardSE.ttc"]
PRINT = "/System/Library/Fonts/Supplemental/Arial.ttf"


def _cases() -> list[dict]:
    out = []
    for subject, i, _kind, steps, wrong in CASES:
        q = PILOT[subject][i]
        out.append({"id": f"{subject[:3]}{i}-wrong", "subject": subject, "index": i, "steps": steps, "wrong": wrong})
        out.append({"id": f"{subject[:3]}{i}-right", "subject": subject, "index": i, "steps": q["solution_steps"], "wrong": None})
    return out


def _wrap(text: str, font, width: int, draw) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if draw.textlength(trial, font=font) <= width:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    return lines + [cur] if cur else lines


def render(case: dict, path: Path, seed: int) -> None:
    rnd = random.Random(seed)
    W, H = 1240, 1500
    page = Image.new("RGB", (W, H), (250, 248, 240))
    d = ImageDraw.Draw(page)
    for y in range(180, H, 62):  # ruled lines
        d.line([(60, y), (W - 60, y)], fill=(190, 205, 225), width=2)
    d.line([(110, 0), (110, H)], fill=(225, 150, 150), width=2)
    q = PILOT[case["subject"]][case["index"]]
    big = ImageFont.truetype(PRINT, 30)
    y = 50
    for ln in _wrap("Q. " + q["text"], big, W - 200, d):
        d.text((130, y), ln, fill=(30, 30, 30), font=big)
        y += 40
    font = ImageFont.truetype(rnd.choice(FONTS), 46)
    ink = rnd.choice([(25, 40, 120), (20, 20, 25), (40, 60, 150)])
    y = 260
    for step in case["steps"]:
        x = 140
        for ch in step:  # a little jitter per character, like a hand
            d.text((x, y + rnd.randint(-3, 3)), ch, fill=ink, font=font)
            x += d.textlength(ch, font=font) + rnd.randint(-1, 2)
        y += 124
    page = page.rotate(rnd.uniform(-3, 3), resample=Image.BICUBIC, fillcolor=(235, 235, 230))
    page = page.filter(ImageFilter.GaussianBlur(0.8))
    arr = np.asarray(page).astype(np.int16) + np.random.RandomState(seed).normal(0, 6, (H, W, 3)).astype(np.int16)
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(path, quality=88)


def _question(subject: str, i: int) -> PracticeQuestion:
    q = PILOT[subject][i]
    return PracticeQuestion(
        subject=subject.capitalize(), topic=q["topic"], difficulty=q["difficulty"], text=q["text"], answer_domain=q["answer_domain"],
        expected_solution_graph=[{"label": "standard method", "steps": [{"step": t, "description": None} for t in q["solution_steps"]]}],
        final_answer={"text": q["final_answer"]},
        known_misconceptions=[{"code": f"guardian-{n + 1}", "description": m} for n, m in enumerate(q["common_mistakes"])],
    )


def _digits(s: str) -> str:
    import re
    return "".join(re.findall(r"\d", s))


async def grade(case: dict, photo: Path, st) -> dict:
    img = cv2.imread(str(photo))
    q = _question(case["subject"], case["index"])
    ext = await pe.extract_steps(img, q.text, st.openai_api_key, subject=q.subject, model=st.practice_vision_model, zoom=st.practice_vision_zoom)
    if ext.get("steps"):
        ext = await pe.verify_steps(img, ext, st.openai_api_key, model=st.practice_verify_model)
    read = [s.get("text", "") for s in ext.get("steps", [])]
    gate_d = ps.run_gate_d(read, None) if read else None
    if ext.get("overall_confidence", 0) <= 0.3 or not read:
        v = {"validation_status": "unreadable", "error_step_index": None}
    else:
        v = await ps.validate_step(
            q, ext["steps"], gate_d, ollama_base_url=st.ollama_base_url, ollama_model=st.ollama_brain_model,
            openai_api_key=st.openai_api_key, local_enabled=False, cloud_model=st.practice_validate_model, confirm_model=st.practice_validate_confirm_model,
        )
    status, idx = v["validation_status"], v.get("error_step_index")
    flagged = status in ps._MISTAKE_STATUSES
    want = case["steps"]
    read_ok = len(read) == len(want) and _digits(" ".join(read)) == _digits(" ".join(want))
    if case["wrong"] is None:
        verdict_ok, idx_ok = (not flagged and status != "unreadable"), None
    else:
        verdict_ok, idx_ok = flagged, (flagged and idx == case["wrong"])
    return {"id": case["id"], "kind": "right" if case["wrong"] is None else "wrong", "read_ok": read_ok, "verdict_ok": verdict_ok, "step_ok": idx_ok, "status": status, "flagged_step": idx, "read": read}


async def main() -> None:
    mode, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    cases = _cases()
    if mode == "render":
        for n, c in enumerate(cases):
            render(c, out / f"{c['id']}.jpg", seed=n + 1)
        print(f"drew {len(cases)} pages in {out}")
        return
    from app import ai_usage

    ai_usage.install()
    tracker = ai_usage.start()
    st = get_settings()
    work = [(c, out / f"{c['id']}.jpg") for c in cases]
    if len(sys.argv) > 3:
        for n, r in enumerate(json.load(open(sys.argv[3]))):
            work.append(({"id": f"real{n}", "subject": r["subject"], "index": r["index"], "steps": r["steps"], "wrong": r.get("wrong")}, Path(r["photo"])))
    sem = asyncio.Semaphore(3)

    async def one(c, p):
        async with sem:
            try:
                return await grade(c, p, st)
            except Exception as exc:  # one bad page must not stop the table
                return {"id": c["id"], "kind": "right" if c["wrong"] is None else "wrong", "read_ok": False, "verdict_ok": False, "step_ok": None, "status": f"error: {exc}"[:60], "flagged_step": None, "read": []}

    rows = await asyncio.gather(*(one(c, p) for c, p in work))
    print(f"{'case':14} {'read':5} {'verdict':8} {'step':5} status")
    for r in rows:
        print(f"{r['id']:14} {'ok' if r['read_ok'] else 'NO':5} {'ok' if r['verdict_ok'] else 'NO':8} "
              f"{'-' if r['kind'] == 'right' else ('ok' if r['step_ok'] else 'NO'):5} {r['status']} (flagged {r['flagged_step']})")
    wrong = [r for r in rows if r["kind"] == "wrong"]
    right = [r for r in rows if r["kind"] == "right"]
    pct = lambda a, b: f"{sum(a)}/{len(a)}" if a else "n/a"
    print(f"\nread the page correctly : {pct([r['read_ok'] for r in rows], rows)}")
    print(f"correct work left alone : {pct([r['verdict_ok'] for r in right], right)}")
    print(f"mistake caught          : {pct([r['verdict_ok'] for r in wrong], wrong)}")
    print(f"right step pointed at   : {pct([bool(r['step_ok']) for r in wrong], wrong)}")
    print(f"AI cost                : ${tracker.usd:.3f} for {len(rows)} pages = ${tracker.usd / max(1, len(rows)):.4f} a page, {len(tracker.calls)} calls "
          f"(vision {st.practice_vision_model}, verify {st.practice_verify_model}, validate {st.practice_validate_model} confirmed by {st.practice_validate_confirm_model}, zoom {st.practice_vision_zoom})")
    for k, v in tracker.summary()["by"].items():
        print(f"    {k:55} x{v['calls']:<3} {v['model']:13} ${v['usd']:.4f}  {v['usd'] / max(1, len(rows)) * 1000:.2f} milli-dollars a page")
    json.dump(rows, open(out / "results.json", "w"), indent=1)


if __name__ == "__main__":
    asyncio.run(main())
