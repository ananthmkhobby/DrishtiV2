from app import tutor


def test_grounded_accepts_numbers_the_child_wrote():
    assert tutor._grounded("You wrote 3 + 13 = 26.", "3 + 13 = 26")


def test_grounded_rejects_invented_number():
    assert not tutor._grounded("You wrote that 3 times 13 equals 28.", "3 + 13 = 26")


def test_grounded_allows_no_numbers():
    assert tutor._grounded("You added instead of multiplying.", "3 + 13 = 26")
