"""Textbook library: upload a PDF with grade/subject/child, read it from the tablet, search it, keep families apart."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.main import app
from app.models.teacher import Teacher
from app.security import create_device_token, create_guardian_token, hash_password

V1 = "/v1"


def make_pdf(pages: list[str]) -> bytes:
    """A tiny valid PDF with one line of text per page (enough for the text extractor)."""
    objs, kids = [], []
    for i, text in enumerate(pages):
        pg, ct = 3 + i * 2, 4 + i * 2
        kids.append(f"{pg} 0 R")
        stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET"
        objs.append((pg, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {ct} 0 R /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>"))
        objs.append((ct, f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"))
    objs = [(1, "<< /Type /Catalog /Pages 2 0 R >>"), (2, f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>")] + objs
    out, offs = b"%PDF-1.4\n", {}
    for n, body in objs:
        offs[n] = len(out)
        out += f"{n} 0 obj\n{body}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for n, _ in objs:
        out += f"{offs[n]:010d} 00000 n \n".encode()
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()


@pytest.fixture(autouse=True)
def real_auth(tmp_path):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False, upload_dir=str(tmp_path))
    yield
    app.dependency_overrides.pop(get_settings, None)


def H(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


async def family(client: AsyncClient, db: AsyncSession):
    mum = Teacher(name="Mum", email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("pw-long-enough"), is_active=True)
    db.add(mum)
    await db.commit()
    P = H(create_guardian_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": "Advika", "grade": "6"})).json()
    return mum, P, kid, H(create_device_token(mum.id))


async def upload(client, P, pdf=None, **over):
    data = {"title": "Maths Part 1", "subject": "maths", "grade": "6", **over}
    return await client.post(f"{V1}/textbooks", headers=P, data=data, files={"file": ("book.pdf", pdf or make_pdf(["Exercise 12 B", "1. 3/4 + 1/8", "Chapter 7 Hygiene"]), "application/pdf")})


@pytest.mark.asyncio
async def test_upload_list_read_and_search(client: AsyncClient, db: AsyncSession):
    _, P, kid, T = await family(client, db)
    r = await upload(client, P, child_id=kid["id"], publisher="NCERT")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["subject"] == "Maths" and b["grade"] == "6" and b["pages"] == 3 and b["searchable"] and b["child_name"] is None
    listed = (await client.get(f"{V1}/textbooks", headers=T, params={"child_id": kid["id"]})).json()["books"]
    assert [x["title"] for x in listed] == ["Maths Part 1"] and listed[0]["child_name"] == "Advika"  # the tablet can see it
    pdf = await client.get(f"{V1}/textbooks/{b['id']}/file", headers=T)
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-" and pdf.headers["content-type"] == "application/pdf"
    assert (await client.get(f"{V1}/textbooks/{b['id']}/search", headers=T, params={"q": "exercise 12"})).json() == {"pages": [1]}
    assert (await client.get(f"{V1}/textbooks/{b['id']}/search", headers=T, params={"q": "hygiene"})).json() == {"pages": [3]}


@pytest.mark.asyncio
async def test_only_a_guardian_can_upload_or_delete(client: AsyncClient, db: AsyncSession):
    _, P, _, T = await family(client, db)
    assert (await upload(client, T)).status_code == 403
    b = (await upload(client, P)).json()
    assert (await client.delete(f"{V1}/textbooks/{b['id']}", headers=T)).status_code == 403
    assert (await client.delete(f"{V1}/textbooks/{b['id']}", headers=P)).status_code == 204
    assert (await client.get(f"{V1}/textbooks", headers=P)).json()["books"] == []


@pytest.mark.asyncio
async def test_families_cannot_see_each_others_books(client: AsyncClient, db: AsyncSession):
    _, P1, _, _ = await family(client, db)
    _, P2, _, T2 = await family(client, db)
    b = (await upload(client, P1)).json()
    assert (await client.get(f"{V1}/textbooks", headers=T2)).json()["books"] == []
    assert (await client.get(f"{V1}/textbooks/{b['id']}/file", headers=T2)).status_code == 404
    assert (await client.delete(f"{V1}/textbooks/{b['id']}", headers=P2)).status_code == 404


@pytest.mark.asyncio
async def test_only_pdfs_and_real_children_are_accepted(client: AsyncClient, db: AsyncSession):
    _, P, _, _ = await family(client, db)
    assert (await upload(client, P, pdf=b"not a pdf")).status_code == 400
    assert (await upload(client, P, pdf=b"%PDF-1.4 garbage")).json()["error"] == "PDF_UNREADABLE"
    assert (await upload(client, P, child_id=str(uuid.uuid4()))).status_code == 404


@pytest.mark.asyncio
async def test_a_book_for_one_child_is_hidden_from_a_sibling(client: AsyncClient, db: AsyncSession):
    _, P, kid, T = await family(client, db)
    other = (await client.post(f"{V1}/children", headers=P, json={"name": "Sibling", "grade": "2"})).json()
    await upload(client, P, child_id=kid["id"], title="Only Advika")
    await upload(client, P, title="Everyone")
    titles = lambda r: sorted(x["title"] for x in r.json()["books"])
    assert titles(await client.get(f"{V1}/textbooks", headers=T, params={"child_id": other["id"]})) == ["Everyone"]
    assert titles(await client.get(f"{V1}/textbooks", headers=T, params={"child_id": kid["id"]})) == ["Everyone", "Only Advika"]


def test_school_note_is_read_per_subject():
    from app.school_note import parse_note, task_text, task_title

    n = parse_note("*Message from School :*\nDear Parent, HW (10-Dec-2026): (VI-A) - BIOLOGY : Read the chapter no - 7 and Hygiene "
                   "(pg - 85 - 86) Disease. MATHS : Solve the odd number from Question 2, 3, 5 and 6 from exercise - 12 B.\n"
                   "Regards, LITTLE FLOWER PUBLIC SCHOOL - Bangalore")
    assert n.class_hint == "VI-A" and [t.subject for t in n.tasks] == ["Biology", "Maths"]
    bio, maths = n.tasks
    assert (bio.chapter, bio.pages) == ("7", (85, 86)) and task_title(bio) == "Biology: Chapter 7"
    assert (maths.exercise, maths.questions, maths.pick, maths.chosen) == ("12 B", [2, 3, 5, 6], "odd", [3, 5])
    assert task_title(maths) == "Maths: Exercise 12 B" and "questions 3, 5" in task_text(maths)
    assert parse_note("1. 3/4 + 1/8\n2. Solve 2x + 3 = 11").tasks == []  # a plain question list is not a school note


# ─── Matching a school note to the textbook ───────────────────────────────────

PAGES = [
    "Chapter 7 Hygiene\nDiseases spread through dirty water.",
    "Exercise 12 A\n1. Add 2/5 and 1/5\n2. Subtract 1/4 from 3/4",
    "Exercise 12 B\n1. Add 3/4 and 1/8\n2. Find the area of a 5 cm by\n7 cm rectangle\n3. Solve 2x + 3 = 11\n"
    "4. A pencil costs 6 rupees. Cost of 7?\n5. Simplify 12/18\n6. Write 0.75 as a fraction",
    "7. Extra question that spills onto the next page\nExercise 12 C\n1. Something else",
]


def fake_book(subject="Maths", grade="6", child_id=None, pages=PAGES) -> "Textbook":
    from app.models.textbook import Textbook
    return Textbook(id=uuid.uuid4(), parent_id=uuid.uuid4(), child_id=child_id, title="Mathematics Grade 6", subject=subject,
                    grade=grade, file_path="x.pdf", size_bytes=1, page_count=len(pages), pages_text=pages)


def test_the_exercise_is_found_and_only_the_asked_questions_are_taken():
    from app.homework_from_note import find_exercise
    from app.school_note import parse_note

    maths = parse_note("MATHS : Solve the odd number from Question 2, 3, 5 and 6 from exercise - 12 B.").tasks[0]
    f = find_exercise(fake_book(), maths)
    assert f.page == 3 and [n for n, _ in f.asked] == [3, 5]
    assert f.asked[0][1] == "Solve 2x + 3 = 11" and f.asked[1][1] == "Simplify 12/18"
    assert [n for n, _ in f.extra] == [1, 2] and f.missing == []          # the exercise's other questions, as extra practice
    assert "area of a 5 cm by 7 cm rectangle" in f.extra[1][1]             # a question split over two lines is rejoined


def test_exercise_name_variants_and_spillover_pages():
    from app.homework_from_note import find_exercise
    from app.school_note import parse_note

    t = parse_note("MATHS : Do Q 7 of Ex. 12B").tasks[0]
    f = find_exercise(fake_book(), t)
    assert f is not None and [n for n, _ in f.asked] == [7] and f.asked[0][1].startswith("Extra question")
    assert find_exercise(fake_book(), parse_note("MATHS : Do exercise 99 Z").tasks[0]) is None


def test_subjects_match_loosely_but_not_wildly():
    from app.homework_from_note import same_subject

    assert same_subject("Maths", "Mathematics") and same_subject("Biology", "Science") and same_subject("Social Studies", "History")
    assert not same_subject("Maths", "English")


NOTE = ("Dear Parent, HW (10-Dec-2026): (VI-A) - BIOLOGY : Read the chapter no - 7 and Hygiene (pg - 85 - 86) Disease. "
        "MATHS : Solve the odd number from Question 2, 3, 5 and 6 from exercise - 12 B. Regards, LITTLE FLOWER PUBLIC SCHOOL")


@pytest.mark.asyncio
async def test_whatsapp_note_pulls_questions_from_the_uploaded_book(client: AsyncClient, db: AsyncSession):
    from tests.test_onboarding import TW_TOKEN, TW_URL, auth, register_and_link, twilio_call, use_settings, verified_parent
    sender, token = await verified_parent(client)
    from sqlalchemy import select
    mum = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    book = fake_book()
    book.parent_id = mum.id
    db.add(book)
    await db.commit()

    r = await client.post(f"{V1}/whatsapp/twilio", data=twilio_call(sender, text=NOTE)[0], headers=twilio_call(sender, text=NOTE)[1])
    assert "Exercise 12 B, questions 3, 5" in r.text and "page 3" in r.text and "2 extra practice" in r.text
    kid = (await client.get(f"{V1}/children", headers=auth(token))).json()[0]["id"]
    hw = (await client.get(f"{V1}/kid/children/{kid}/homework", headers=auth(token))).json()["homework"]
    maths = next(h for h in hw if h["subject"] == "Maths")
    assert maths["title"] == "Maths: Exercise 12 B" and maths["total"] == 4   # questions 3 and 5, plus 2 extra
    assert next(h for h in hw if h["subject"] == "Biology")["total"] == 1

    form, headers = twilio_call(sender, text="undo")
    assert "removed the 2 homework" in (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).text
    assert (await client.get(f"{V1}/kid/children/{kid}/homework", headers=auth(token))).json()["homework"] == []
    form, headers = twilio_call(sender, text="undo")
    assert "nothing to undo" in (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).text


@pytest.mark.asyncio
async def test_note_without_a_book_still_assigns_the_schools_words_and_says_why(client: AsyncClient):
    from tests.test_onboarding import twilio_call, verified_parent
    sender, _ = await verified_parent(client)
    form, headers = twilio_call(sender, text=NOTE)
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert "Added 2 homework" in r.text and "no Maths book uploaded yet" in r.text


# ─── Found by trying a real NCERT chapter ─────────────────────────────────────

def test_sideways_running_heads_and_printer_footers_are_removed_but_content_stays():
    from app.textbook_text import clean_pages

    heads = "retaW\nfo\nsetatS"           # "Water of States", set sideways and repeated on every page
    pages = [f"{heads}\nThe water cycle moves water of the Earth.\n{i}\nReprint 2026-27\nChapter 8.indd {i} 10/4/2024 3:12 PM" for i in range(8)]
    pages[3] += "\n1. Which one is right?\n(i) the first\n(ii) the second"
    out = clean_pages(pages)
    assert all("retaW" not in p and "Reprint" not in p and ".indd" not in p for p in out)
    assert "The water cycle moves water of the Earth." in out[0] and "(ii) the second" in out[3]
    assert clean_pages(["Take the saw\nsaw\nnow", "was it", "it was"])[0] == "Take the saw\nsaw\nnow"  # real words are never mistaken for it


def test_end_of_chapter_questions_with_sub_parts_and_a_page_break():
    from app.homework_from_note import find_exercise
    from app.school_note import parse_note, task_title

    pages = ["Summary line.\nLet us enhance our learning\n1. Which best describes condensation?\n(i) first\n(ii) second\n2. Name a liquid that evaporates.\n"
             "3. Usually sludge is removed and left in heaps. Afterward, it is used as",
             "manure. Explain how.\n4. How is water present in the solid state?"]
    t = parse_note("SCIENCE : Chapter 8 - Do the questions 1 to 3 from Let us enhance our learning.").tasks[0]
    assert (t.exercise, t.questions, t.chapter) == ("ENHANCE", [1, 2, 3], "8") and task_title(t) == "Science: Enhance our learning"
    f = find_exercise(fake_book("Science", pages=pages), t)
    assert [n for n, _ in f.asked] == [1, 2, 3] and "(ii) second" in f.asked[0][1]
    assert f.asked[2][1].endswith("used as manure. Explain how.")   # the question that continues on the next page is whole
    assert [n for n, _ in f.extra] == [4]


# ─── A chapter or a topic instead of a named exercise ─────────────────────────

CHAPTERS = [
    "Chapter 4 Decimals\nDecimals are numbers with a point.",
    "Exercise 4 A\n1. Write 0.5 as a fraction\n2. Add 1.2 and 3.4",
    "Chapter 5 Fractions\nA fraction is a part of a whole.",
    "Exercise 5 A\n1. Add 1/4 and 2/4\n2. Subtract 1/8 from 5/8\n3. What is the simplest form of 6/8?\n4. Find 3/4 of 20\n"
    "5. Compare 2/3 and 3/4\n6. Which is greater: 5/6 or 4/5?",
    "7. Write three fractions equal to 1/2\n8. Find the sum of 1/3 and 1/6\n9. Divide 3/4 by 1/2\n10. Express 0.25 as a fraction\n"
    "11. Round 3/7 to the nearest half\n12. Order 1/2, 1/3, 1/4 from the smallest",
    "Chapter 6 Geometry\nExercise 6 A\n1. Name a shape with four equal sides",
]


def test_a_chapter_gives_a_spread_of_its_own_questions_and_stops_at_the_next_chapter():
    from app.homework_from_note import CHAPTER_QUESTIONS, find_chapter
    from app.school_note import parse_note

    t = parse_note("Maths: chapter 5 fractions").tasks[0]
    c = find_chapter(fake_book(pages=CHAPTERS), t)
    assert (c.first, c.last, c.chapter) == (3, 5, "5")
    nums = [n for n, _ in c.questions]
    assert len(nums) == CHAPTER_QUESTIONS and nums == sorted(nums) and nums[0] == 1 and nums[-1] == 12
    assert all(n <= 12 for n in nums)                       # nothing from Geometry
    assert "Name a shape" not in " ".join(q for _, q in c.questions)


def test_a_topic_alone_finds_its_chapter_and_a_page_range_is_honoured():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    c = find_chapter(fake_book(pages=CHAPTERS), parse_note("Maths: fractions").tasks[0])
    assert c is not None and c.chapter == "5" and c.first == 3
    p = find_chapter(fake_book(pages=CHAPTERS), parse_note("Maths: solve pg 4-5").tasks[0])
    assert p is not None and (p.first, p.last) == (4, 5)


def test_nothing_is_invented_when_the_book_has_no_such_chapter_or_no_text():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    assert find_chapter(fake_book(pages=CHAPTERS), parse_note("Maths: chapter 9 volcanoes").tasks[0]) is None
    assert find_chapter(fake_book(pages=["", "", ""]), parse_note("Maths: chapter 5 fractions").tasks[0]) is None   # a scanned book with no text
    assert find_chapter(fake_book(pages=["Chapter 5 Fractions\nAll prose, no questions."]), parse_note("Maths: chapter 5").tasks[0]) is None


@pytest.mark.asyncio
async def test_whatsapp_chapter_note_becomes_homework_from_the_book(client: AsyncClient, db: AsyncSession):
    from tests.test_onboarding import auth, twilio_call, verified_parent
    sender, token = await verified_parent(client)
    from sqlalchemy import select
    mum = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    book = fake_book(pages=CHAPTERS)
    book.parent_id = mum.id
    db.add(book)
    await db.commit()

    form, headers = twilio_call(sender, text="Maths: chapter 5 fractions")
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert "Chapter 5: Fractions, 8 practice questions from Mathematics Grade 6, pages 3-5" in r.text, r.text
    kid = (await client.get(f"{V1}/children", headers=auth(token))).json()[0]["id"]
    hw = (await client.get(f"{V1}/kid/children/{kid}/homework", headers=auth(token))).json()["homework"]
    assert [(h["title"], h["total"]) for h in hw] == [("Maths: Chapter 5: Fractions", 8)]


# ─── Real-world shapes: no colon, no subject, a chapter number that is only a picture, in-text questions ──

NCERT = [
    "“Facts are not science.”\nCHAPTER\nChemical Reactions\nand Equations\nConsider the following situations of daily life.",
    "You must have observed that magnesium ribbon burns with a dazzling white flame.",
    "1.1.1 Writing a Chemical Equation\nChemical equations can be made more concise.",
    "Questions\n1. Why should a magnesium ribbon be cleaned before burning in air?\n2. Write the balanced equation for the following chemical reactions.",
    "1.2.2 Decomposition Reaction\nTake about 2 g ferrous sulphate crystals in a dry boiling tube.",
    "What you have learnt\nA chemical equation represents a chemical reaction.\n"
    "1. Why should a magnesium ribbon be cleaned before burning in air? Explain it in detail.\n"
    "2. Write the balanced equation for the following chemical reactions in full.\n3. What does one mean by exothermic and endothermic reactions?\n"
    "4. Why is respiration considered an exothermic reaction? Explain.\n5. Why do we apply paint on iron articles?",
]


def test_a_message_with_no_colon_or_no_subject_is_still_read():
    from app.school_note import parse_note

    t = parse_note("Science chapter 1").tasks[0]
    assert (t.subject, t.chapter) == ("Science", "1")
    u = parse_note("chapter 1 homework").tasks[0]
    assert (u.subject, u.chapter) == ("", "1")
    assert parse_note("Hi").tasks == [] and parse_note("Science is fun").tasks == []


def test_a_chapter_number_that_is_only_a_picture_is_found_by_its_sections_and_only_exercise_questions_are_used():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    c = find_chapter(fake_book("Science", pages=NCERT), parse_note("Science chapter 1").tasks[0])
    assert c is not None and c.first == 1 and c.last == 6
    texts = [q for _, q in c.questions]
    assert len(texts) == 5 and texts[0].endswith("Explain it in detail.")      # the end-of-chapter ones, not the shorter in-text box


@pytest.mark.asyncio
async def test_whatsapp_chapter_without_colon_or_subject_becomes_homework_and_a_greeting_explains_how(client: AsyncClient, db: AsyncSession):
    from tests.test_onboarding import auth, twilio_call, verified_parent
    sender, token = await verified_parent(client)
    from sqlalchemy import select
    mum = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    book = fake_book("Science", pages=NCERT)
    book.parent_id = mum.id
    db.add(book)
    await db.commit()

    form, headers = twilio_call(sender, text="hi")
    assert "To add homework" in (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).text
    for msg, title in (("Science chapter 1", "Science: Chapter 1"), ("chapter 1 please", "Science: Chapter 1")):
        form, headers = twilio_call(sender, text=msg)
        r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
        assert "practice questions from Mathematics Grade 6" in r.text, r.text
    kid = (await client.get(f"{V1}/children", headers=auth(token))).json()[0]["id"]
    hw = (await client.get(f"{V1}/kid/children/{kid}/homework", headers=auth(token))).json()["homework"]
    assert {(h["title"], h["total"]) for h in hw} == {("Science: Chapter 1: Chemical Reactions and Equations", 5)}


# ─── Finding the chapter from keywords ────────────────────────────────────────

TWO = [
    "CHAPTER\nAcids, Bases and Salts\nAcids taste sour. Bases feel soapy. Litmus paper changes colour in acids and bases.",
    "2.1 Indicators\nTurmeric and litmus are indicators. An acid turns blue litmus red.",
    "Questions\n1. Name two natural indicators that change colour with acids\n2. What happens to litmus paper in a base solution?\n3. Why is lemon juice sour? Explain.",
    "CHAPTER\nMetals and Non-metals\nMetals are shiny and conduct heat. Iron rusts when it meets moisture and air.",
    "3.1 Rusting\nRusting of iron needs both air and water. Painting and galvanising prevent rust.",
    "Questions\n1. Why does an iron nail rust faster in salty water?\n2. Name two ways of preventing rust on iron articles\n3. Which metal is the best conductor of electricity? Explain.",
]


def test_keywords_find_the_chapter_across_a_book_with_several_chapters_and_inflected_words():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    book = fake_book("Science", pages=TWO)
    for msg, first in (("Science: litmus and indicators", 1), ("Science: how iron rusts", 4), ("Science: preventing rust", 4), ("Science: acids", 1)):
        c = find_chapter(book, parse_note(msg).tasks[0])
        assert c is not None and c.first == first, (msg, c and c.first)
    c = find_chapter(book, parse_note("Science: acids and bases").tasks[0])
    assert c.title == "Acids, Bases and Salts"
    assert find_chapter(book, parse_note("Science: photosynthesis").tasks[0]) is None
    # a note that mixes unrelated words is still matched by the majority, never by one lucky word
    assert find_chapter(book, parse_note("Science: volcano earthquake rust").tasks[0]) is None


def test_an_ambiguous_topic_tells_the_parent_which_other_chapter_also_fits():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    c = find_chapter(fake_book("Science", pages=TWO), parse_note("Science: iron litmus air").tasks[0])
    assert c is not None and c.alt


def test_the_best_book_wins_when_a_family_has_two_for_one_subject():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    t = parse_note("Science: rusting of iron").tasks[0]
    a, b = find_chapter(fake_book("Science", pages=NCERT), t), find_chapter(fake_book("Science", pages=TWO), t)
    assert (a is None or a.score < b.score) and b.first == 4


# ─── Answer keys for a book's questions ───────────────────────────────────────

def test_the_ai_answer_is_checked_before_it_becomes_a_key():
    from app.answer_keys import clean_keys

    good = {"index": 1, "answer_domain": "conceptual", "solution_steps": ["Oxide layer forms", "It must be removed"], "final_answer": "To remove the oxide layer",
            "common_mistakes": ["Because it is dirty"]}
    raw = {"keys": [good, {"index": 1, **good}, {"index": 9, **good}, {"index": 2, "final_answer": "", "solution_steps": ["x"]},
                    {"index": 3, "final_answer": "5", "solution_steps": []}, "junk", {"index": "2", "final_answer": "a", "solution_steps": ["b"]}]}
    out = clean_keys(raw, 3)
    assert list(out) == [1] and out[1]["domain"] == "conceptual" and out[1]["mistakes"] == ["Because it is dirty"]
    assert clean_keys("nonsense", 3) == {} and clean_keys({"keys": None}, 3) == {}


@pytest.mark.asyncio
async def test_keys_are_written_onto_the_questions_that_have_none(client: AsyncClient, db: AsyncSession, monkeypatch):
    from sqlalchemy import select

    from app import answer_keys
    from app.models.practice_question import PracticeQuestion
    from tests.test_onboarding import verified_parent

    sender, token = await verified_parent(client)
    from app.models.teacher import Teacher
    mum = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    from app.routers import family
    s = await family._create_homework(db, mum.id, family.HomeworkIn(title="Science: Chapter 1", subject="Science", questions=[
        family.QuestionIn(text="Why is a magnesium ribbon cleaned before burning?"),
        family.QuestionIn(text="Name the product formed", final_answer="magnesium oxide", solution_steps=["Mg + O2 gives MgO"]),   # already has a key
        family.QuestionIn(text="Draw the set-up of the experiment"),
    ]))

    async def fake(system, user, key, timeout):
        assert "magnesium ribbon burns" in user and "1. Why is a magnesium ribbon cleaned" in user and "Name the product" not in user
        return {"keys": [{"index": 1, "answer_domain": "conceptual", "solution_steps": ["A layer of oxide forms on it", "It would block the burning"],
                          "final_answer": "To remove the oxide layer", "common_mistakes": ["Because it is dirty"]}, None]}

    monkeypatch.setattr("app.services.practice_service._call_generate_llm", fake)
    assert await answer_keys.fill_keys(s.id, "The magnesium ribbon burns with a dazzling flame.", "k", "Science", "6") == 1
    rows = (await db.execute(select(PracticeQuestion).where(PracticeQuestion.session_id == s.id).order_by(PracticeQuestion.position))).scalars().all()
    await db.refresh(rows[0]); await db.refresh(rows[1]); await db.refresh(rows[2])
    assert rows[0].final_answer == {"text": "To remove the oxide layer"} and rows[0].answer_domain == "conceptual"
    assert rows[0].known_misconceptions[0]["description"] == "Because it is dirty"
    assert rows[1].final_answer == {"text": "magnesium oxide"}      # untouched
    assert rows[2].final_answer is None                              # the AI was not sure: stays key-less, as before


@pytest.mark.asyncio
async def test_a_failing_ai_or_no_key_changes_nothing():
    import uuid

    from app import answer_keys

    assert await answer_keys.fill_keys(uuid.uuid4(), "text", "") == 0       # nothing to fill, no error
    answer_keys.schedule(uuid.uuid4(), "text", "")                          # no key: silently does nothing
    answer_keys.schedule(uuid.uuid4(), "", "k")                             # no book text: silently does nothing


def test_a_question_stops_where_the_books_next_box_begins():
    from app.homework_from_note import find_chapter
    from app.school_note import parse_note

    book = fake_book("Science", pages=["Chapter 1 Rust\nExercise 1 A\n1. Explain the following terms with one example each. (a) Corrosion (b) Rancidity Group Activity Perform the following test\n2. Why do we apply paint on iron articles?"])
    c = find_chapter(book, parse_note("Science chapter 1").tasks[0])
    assert dict(c.questions)[1].endswith("(b) Rancidity") and "Group Activity" not in " ".join(q for _, q in c.questions)
