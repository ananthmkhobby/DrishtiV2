"""
A small pilot set of JEE-Main-style questions (30: ten each of Maths, Physics, Chemistry), written for this project.

Purpose: find out whether Drishti can read a student's handwritten working at this level and mark it fairly, before anyone
builds a full previous-year-question bank. Every question has a worked solution, a final answer and the slips students
usually make, so the grader has something to compare against. The numbers are checked in tests/test_jee_pilot.py.
"""
from __future__ import annotations

SUBJECTS = ("maths", "physics", "chemistry")
TITLES = {"maths": "JEE pilot: Maths", "physics": "JEE pilot: Physics", "chemistry": "JEE pilot: Chemistry"}


def q(topic, difficulty, text, steps, answer, mistakes, domain="numeric"):
    return {"topic": topic, "difficulty": difficulty, "text": text, "solution_steps": steps, "final_answer": answer,
            "common_mistakes": mistakes, "answer_domain": domain}


PILOT: dict[str, list[dict]] = {
    "maths": [
        q("Sequences and series", "easy", "Find the sum of the first 20 terms of the arithmetic progression 3, 7, 11, 15, ...",
          ["a = 3 and d = 4", "S_n = n/2 [2a + (n - 1)d]", "S_20 = 10 [6 + 19 x 4] = 10 x 82"], "820",
          ["Using n = 20 as the last term", "Taking d = 3"]),
        q("Permutations", "easy", "How many different arrangements are there of the letters of the word LEVEL?",
          ["5 letters, with L repeated twice and E repeated twice", "Arrangements = 5! / (2! x 2!)", "= 120 / 4"], "30",
          ["Forgetting to divide for the repeated E", "Dividing by 2! only once"]),
        q("Definite integrals", "medium", "Evaluate the integral of sin^2(x) dx from x = 0 to x = pi/2.",
          ["sin^2 x = (1 - cos 2x) / 2", "Integral = [x/2 - sin(2x)/4] from 0 to pi/2", "= pi/4 - 0"], "pi/4",
          ["Integrating sin^2 x as sin^3 x / 3", "Leaving out the 1/2 in the identity"], "algebraic"),
        q("Limits", "medium", "Find the limit of (1 - cos 2x) / x^2 as x tends to 0.",
          ["1 - cos 2x = 2 sin^2 x", "Limit = 2 x (sin x / x)^2", "= 2 x 1"], "2",
          ["Writing 1 - cos 2x = sin^2 x", "Using 1/2 as the limit of (1 - cos x) / x^2 without adjusting for 2x"]),
        q("Coordinate geometry", "medium", "Find the distance of the point (2, 3) from the line 3x + 4y - 5 = 0.",
          ["Distance = |3(2) + 4(3) - 5| / sqrt(3^2 + 4^2)", "= |6 + 12 - 5| / 5", "= 13 / 5"], "13/5 (2.6)",
          ["Dividing by 25 instead of 5", "Dropping the -5"]),
        q("Determinants", "medium", "If A is the matrix with rows (1, 2) and (3, 4), find the determinant of A cubed.",
          ["det A = 1 x 4 - 2 x 3 = -2", "det (A^3) = (det A)^3", "= (-2)^3"], "-8",
          ["Computing A cubed entry by entry and slipping", "Using (-2) x 3 = -6"]),
        q("Differentiation", "medium", "Differentiate x^2 e^x and find its value at x = 1.",
          ["Product rule: d/dx (x^2 e^x) = 2x e^x + x^2 e^x", "= (2x + x^2) e^x", "At x = 1: (2 + 1) e"], "3e",
          ["Differentiating e^x as x e^(x-1)", "Forgetting the product rule"], "algebraic"),
        q("Sequences and series", "hard", "Find the sum 1 x 2 + 2 x 3 + 3 x 4 + ... + 10 x 11.",
          ["The general term is n(n + 1)", "Sum = n(n + 1)(n + 2) / 3", "= 10 x 11 x 12 / 3"], "440",
          ["Using n(n + 1)/2 which is the sum of 1 to n", "Stopping at 9 x 10"]),
        q("Combinatorics", "hard", "How many solutions does x + y + z = 10 have in positive integers?",
          ["Let x = a + 1 and so on, so a + b + c = 7 with a, b, c >= 0", "Count = C(7 + 2, 2) = C(9, 2)", "= 36"], "36",
          ["Using C(10 + 2, 2) = 66, which allows zeros", "Using C(10, 3)"]),
        q("Area under curves", "hard", "Find the area enclosed between the curves y = x^2 and y = x.",
          ["They meet where x^2 = x, so x = 0 and x = 1", "On [0, 1] the line is above the parabola", "Area = integral of (x - x^2) = 1/2 - 1/3"],
          "1/6", ["Subtracting in the wrong order and getting -1/6", "Taking the limits as 0 and 2"], "algebraic"),
    ],
    "physics": [
        q("Kinematics", "easy", "A ball is thrown straight up at 20 m/s. Taking g = 10 m/s^2, how high does it rise?",
          ["At the top, v = 0", "v^2 = u^2 - 2gh", "0 = 400 - 20h, so h = 20"], "20 m", ["Using g = 9.8 and rounding", "Forgetting to square u"]),
        q("Current electricity", "easy", "Resistors of 6 ohm and 3 ohm are joined in parallel. What is the equivalent resistance?",
          ["1/R = 1/6 + 1/3 = 1/2", "R = 2"], "2 ohm", ["Adding them as 9 ohm", "Taking the product over the sum wrongly"]),
        q("Work, energy and power", "easy", "Find the kinetic energy of a 2 kg mass moving at 3 m/s.",
          ["KE = 1/2 m v^2", "= 1/2 x 2 x 9"], "9 J", ["Forgetting the 1/2", "Not squaring the speed"]),
        q("Projectile motion", "medium", "A projectile is launched at 30 m/s at 30 degrees above the horizontal. Find its range (g = 10 m/s^2).",
          ["R = u^2 sin(2 theta) / g", "= 900 x sin 60 / 10", "= 90 x (root 3 / 2)"], "45 root 3 m (about 77.9 m)",
          ["Using sin 30 instead of sin 60", "Using u sin theta only"], "algebraic"),
        q("Oscillations", "medium", "A simple pendulum is 1 m long. Taking g = pi^2 m/s^2, find its time period.",
          ["T = 2 pi root(L / g)", "= 2 pi root(1 / pi^2)", "= 2 pi / pi"], "2 s", ["Using T = 2 pi root(g / L)", "Forgetting the 2 pi"]),
        q("Laws of motion", "medium", "A 5 kg block slides down a smooth incline of 30 degrees. Find its acceleration (g = 10 m/s^2).",
          ["Along the incline: m g sin 30 = m a", "a = g sin 30 = 10 x 1/2"], "5 m/s^2", ["Using g cos 30", "Multiplying by the mass"]),
        q("Capacitors", "medium", "A 10 microfarad capacitor is charged to 100 V. How much energy does it store?",
          ["U = 1/2 C V^2", "= 1/2 x 10 x 10^-6 x 10^4"], "0.05 J", ["Using C V^2 without the 1/2", "Not converting microfarad to farad"]),
        q("Ray optics", "medium", "A convex lens has focal length 20 cm. An object is 30 cm from it. Find the image distance.",
          ["Lens formula: 1/v - 1/u = 1/f with u = -30, f = +20", "1/v = 1/20 - 1/30 = 1/60"], "60 cm (on the other side)",
          ["Using 1/v + 1/u = 1/f with the wrong sign", "Taking u as positive"]),
        q("Collisions", "hard", "A 2 kg body moving at 3 m/s hits a 4 kg body at rest and they stick together. Find the loss of kinetic energy.",
          ["Momentum: 2 x 3 = 6 x v, so v = 1 m/s", "Before: 1/2 x 2 x 9 = 9 J", "After: 1/2 x 6 x 1 = 3 J, loss = 6 J"], "6 J",
          ["Saying kinetic energy is conserved", "Finding the final speed and stopping"]),
        q("Radioactivity", "hard", "A radioactive sample has a half-life of 10 days. What fraction of it is left after 30 days?",
          ["30 days is 3 half-lives", "Fraction = (1/2)^3"], "1/8", ["Using 30 / 10 = 3 as the fraction", "Taking 1/6"], "algebraic"),
    ],
    "chemistry": [
        q("Mole concept", "easy", "How many moles are there in 36 g of water? (Molar mass of water is 18 g/mol.)",
          ["n = mass / molar mass", "= 36 / 18"], "2 mol", ["Dividing 18 by 36", "Using atomic mass of oxygen only"]),
        q("Atomic structure", "easy", "An element has the configuration 1s2 2s2 2p6 3s2 3p3. What is its atomic number?",
          ["Add the electrons: 2 + 2 + 6 + 2 + 3"], "15 (phosphorus)", ["Leaving out the 3p electrons"]),
        q("Ionic equilibrium", "easy", "Find the pH of 0.001 M HCl.",
          ["HCl is a strong acid, so [H+] = 10^-3 M", "pH = -log (10^-3)"], "3", ["Using the pOH", "Writing 0.001 as 10^-2"]),
        q("Solutions", "medium", "4 g of NaOH (molar mass 40 g/mol) is dissolved to make 500 mL of solution. Find its molarity.",
          ["Moles = 4 / 40 = 0.1", "Volume = 0.5 L", "Molarity = 0.1 / 0.5"], "0.2 M", ["Dividing by 500 instead of 0.5 L", "Forgetting to convert mL to L"]),
        q("Redox reactions", "medium", "What is the oxidation state of manganese in KMnO4?",
          ["K is +1 and each O is -2", "1 + x + 4(-2) = 0", "x = +7"], "+7", ["Taking K as 0", "Counting only three oxygens"], "conceptual"),
        q("Chemical bonding", "medium", "What is the hybridisation of nitrogen in NH3, and what is the shape of the molecule?",
          ["3 bond pairs and 1 lone pair, so 4 regions", "4 regions means sp3", "The lone pair makes the shape pyramidal"],
          "sp3, trigonal pyramidal", ["Saying tetrahedral shape (that is the electron geometry)", "Saying sp2"], "conceptual"),
        q("Organic chemistry basics", "medium", "How many sigma bonds and how many pi bonds are there in ethene (C2H4)?",
          ["Four C-H sigma bonds", "One C-C sigma and one C-C pi bond"], "5 sigma bonds and 1 pi bond", ["Counting the double bond as two sigma bonds", "Missing the C-H bonds"], "conceptual"),
        q("Mole concept", "medium", "How many molecules are there in 0.5 mol of a gas? (Avogadro's number is 6.022 x 10^23.)",
          ["N = n x N_A", "= 0.5 x 6.022 x 10^23"], "3.011 x 10^23", ["Multiplying by 2 instead of 0.5", "Mistakes with the power of ten"], "algebraic"),
        q("Chemical kinetics", "hard", "A first-order reaction has a rate constant of 0.0693 per minute. Find its half-life.",
          ["t(1/2) = 0.693 / k", "= 0.693 / 0.0693"], "10 minutes", ["Using t(1/2) = k / 0.693", "Using the zero-order formula"]),
        q("Stoichiometry", "hard", "CaCO3 decomposes to CaO and CO2. What mass of CaCO3 is needed to get 11 g of CO2? (Molar masses: CaCO3 100, CO2 44.)",
          ["CaCO3 -> CaO + CO2, one mole to one mole", "Moles of CO2 = 11 / 44 = 0.25", "Mass of CaCO3 = 0.25 x 100"], "25 g",
          ["Using a mass ratio of 100 : 11", "Forgetting the 1 : 1 mole ratio"]),
    ],
}
