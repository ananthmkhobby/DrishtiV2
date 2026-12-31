

def test_i_do_not_know_is_not_graded_as_progress():
    from app.services.practice_service import is_non_answer

    for texts in (["I dont know"], ["I don't know"], ["I do not know"], ["idk"], ["No idea"], ["not sure"], ["?"], ["help me"], ["I dont know it"],
                  ["I dont know", "?"], ["I dont lcnow", "help me"], ["I Dont Know", "help me"], ["I dont know help me answer in all"],
                  ["Pls help", "I cant understand"], ["i dunno"], ["IDK help"]):
        assert is_non_answer(texts), texts
    for texts in (["I dont know why iron rusts but copper does not"], ["2H2 + O2 -> 2H2O"], ["x = 5"], ["Rust forms when iron meets oxygen and water"],
                  ["I know the answer is paint"], ["Paint blocks air and water"], ["I dont know", "x = 5"], [], ["", " "]):
        assert not is_non_answer(texts), texts


def test_a_misread_of_the_same_writing_is_not_new_work():
    """The carry-forward guard compares by similarity, so 'I dont know' and 'I dont lcnow' are the same page."""
    import difflib, re

    def n(t): return re.sub(r"[^a-z0-9]+", "", t.lower())
    assert difflib.SequenceMatcher(None, n("I dont know help me"), n("I Dont lcnow help me")).ratio() >= 0.88
    assert difflib.SequenceMatcher(None, n("2 + 3 = 5"), n("2 + 3 = 5 so x = 7")).ratio() < 0.88
