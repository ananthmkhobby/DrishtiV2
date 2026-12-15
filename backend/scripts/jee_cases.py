"""
Planted-error cases for the JEE test (see jee_eval.py). Each entry points at a question in app/jee_pilot.py and gives the steps a
student "wrote". A case with wrong=None is a correct solution (the grader must NOT flag it); otherwise `wrong` is the 0-based index
of the step that holds the planted mistake (the grader must flag a mistake and point at that step).
"""

# (subject, index in jee_pilot.PILOT[subject], kind, steps written by the "student", wrong step index or None)
CASES = [
    # Maths
    ("maths", 2, "wrong", ["sin^2 x = (1 - cos 2x) / 2", "Integral = [x - sin(2x)/2] from 0 to pi/2", "= pi/2 - 0"], 1),
    ("maths", 3, "wrong", ["1 - cos 2x = sin^2 x", "Limit = (sin x / x)^2", "= 1"], 0),
    ("maths", 5, "wrong", ["det A = 1 x 4 - 2 x 3 = 2", "det (A^3) = (det A)^3", "= 2^3 = 8"], 0),
    ("maths", 7, "wrong", ["The general term is n(n + 1)", "Sum = n(n + 1)(n + 2) / 2", "= 10 x 11 x 12 / 2 = 660"], 1),
    ("maths", 9, "wrong", ["x^2 = x so x = 0 and x = 1", "On [0, 1] the parabola is above the line", "Area = integral of (x^2 - x) = 1/3 - 1/2 = -1/6"], 1),
    # Physics
    ("physics", 3, "wrong", ["R = u^2 sin(theta) / g", "= 900 x sin 30 / 10", "= 90 x 1/2 = 45 m"], 0),
    ("physics", 5, "wrong", ["Along the incline: m g cos 30 = m a", "a = g cos 30 = 10 x (root 3 / 2)", "a = 5 root 3 m/s^2"], 0),
    ("physics", 7, "wrong", ["1/v - 1/u = 1/f with u = +30, f = +20", "1/v = 1/20 + 1/30 = 1/12", "v = 12 cm"], 0),
    ("physics", 8, "wrong", ["Momentum: 2 x 3 = 4 x v, so v = 1.5 m/s", "Before: 1/2 x 2 x 9 = 9 J", "After: 1/2 x 4 x 2.25 = 4.5 J, loss = 4.5 J"], 0),
    # Chemistry
    ("chemistry", 3, "wrong", ["Moles = 4 / 40 = 0.1", "Molarity = 0.1 / 500 = 0.0002 M"], 1),
    ("chemistry", 4, "wrong", ["K is +1 and each O is +2", "1 + x + 4(2) = 0", "x = -9"], 0),
    ("chemistry", 9, "wrong", ["CaCO3 -> CaO + CO2, one mole to one mole", "Moles of CO2 = 11 / 44 = 0.25", "Mass of CaCO3 = 0.25 x 44 = 11 g"], 2),
]

# The correct twin of every wrong case above: the worked solution from the pilot set itself.
CORRECT = [(s, i) for s, i, *_ in CASES]
