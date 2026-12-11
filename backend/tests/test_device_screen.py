"""The ready-to-draw screen the lamp shows (app/routers/device.py build_screen)."""
from types import SimpleNamespace

from app.routers.device import build_screen

PROGRESS = {"total": 3, "position": 2, "question_text": "47 + 58 = ?", "done": False, "can_reveal": False}


def _attempt(**kw):
    base = dict(status="complete", capture_quality_status="ok", capture_quality_reason=None, student_state="progressing",
                validation_reason_code=None, recognized_steps=[], error_step_index=None, counter_question=None,
                explanation_outcome=None, hint_text=None, input_type="image")
    return SimpleNamespace(**{**base, **kw})


def test_nothing_yet_asks_the_child_to_start():
    s = build_screen(PROGRESS, [])
    assert (s["title"], s["tone"], s["headline"]) == ("Question 2 of 3", "idle", "Your turn")
    assert [b["cmd"] for b in s["buttons"]] == ["check", "next"]


def test_a_mistake_with_a_counter_question_offers_the_hint():
    a = _attempt(student_state="stuck", error_step_index=1, counter_question="What is 7 + 8?",
                 recognized_steps=[{"text": "40+50=90"}, {"text": "7+8=16"}, {"text": "106"}])
    s = build_screen(PROGRESS, [a])
    assert s["tone"] == "check" and s["headline"] == "Check step 2." and s["ask"] == "What is 7 + 8?"
    assert [x["mark"] for x in s["steps"]] == ["ok", "wrong", "pending"]
    assert s["buttons"][0] == {"label": "Hint", "cmd": "hint", "primary": True}


def test_a_blurry_look_keeps_the_hint_on_screen_and_adds_a_note():
    hinted = _attempt(student_state="stuck", error_step_index=0, hint_text="Add the ones first.")
    blurry = _attempt(capture_quality_status="rejected_too_blurry", capture_quality_reason="too_blurry", student_state="ambiguous")
    s = build_screen(PROGRESS, [blurry, hinted])
    assert s["hint"] == "Add the ones first." and "blurry" in s["note"]


def test_busy_while_a_photo_is_graded_and_solved_offers_next():
    s = build_screen(PROGRESS, [_attempt(status="processing", student_state=None), _attempt(student_state="solved")])
    assert s["busy"] and s["tone"] == "done"
    assert s["buttons"] == [{"label": "Next", "cmd": "next", "primary": True}]


def test_all_done():
    assert build_screen({**PROGRESS, "done": True}, [])["headline"] == "All done!"


def test_say_reads_the_question_first_then_the_guidance():
    assert build_screen(PROGRESS, [])["say"] == "47 + 58 = ?"
    a = _attempt(student_state="stuck", error_step_index=0, counter_question="What is 7 + 8?")
    assert build_screen(PROGRESS, [a])["say"] == "Check step 1. What is 7 + 8?"


def test_a_spoken_answer_that_was_not_heard_says_so_without_mentioning_writing():
    hinted = _attempt(student_state="stuck", error_step_index=0, hint_text="Add the ones first.")
    for code in ("blank_page", None, "off_topic_content"):
        silent = _attempt(input_type="audio", student_state="ambiguous",
                          validation_reason_code=code)
        note = build_screen(PROGRESS, [silent, hinted])["note"]
        assert note and "writ" not in note.lower() and "see" not in note.lower(), note
    failed = _attempt(input_type="audio", status="failed")
    assert "Press Help" in build_screen(PROGRESS, [failed])["detail"]


def test_say_ends_each_part_with_a_full_stop_so_it_is_read_as_sentences():
    s = build_screen(PROGRESS, [_attempt(student_state="progressing")])
    assert s["say"].startswith("Looking good. Keep going.")
