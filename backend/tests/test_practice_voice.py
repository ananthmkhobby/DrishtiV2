"""Hint and counter-question prompts speak at the child's grade."""



def test_voice_follows_the_grade_and_never_guesses():
    from app.services.practice_service import _voice
    assert "Grade 1-2" in _voice(2) and "Grade 3-5" in _voice(4)
    assert "Grade 6-8" in _voice(7) and "Grade 9-10" in _voice(10)
    assert "Grade" not in _voice(None)  # unknown grade: tone rules only
    assert "ONE question" in _voice(None)
