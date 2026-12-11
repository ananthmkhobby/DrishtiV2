"""
The skill catalogue behind the daily adventure. Original, deliberately small, and meant to be edited by a teacher.

Each strand has an ORDERED list of skills per age band. A child works on the first skill that is not yet secure (their
"frontier"); once it is secure the next one opens. Skills are named in plain words because a parent reads them.

Strands: reading, writing, maths, communication. Critical thinking is not a strand of its own: every activity ends
with a "what makes you think so?" step, so it is practised inside all of them. World (explore), feelings and fun are
activity types without a mastery score, so they are not here.
"""
from __future__ import annotations

from dataclasses import dataclass

STRANDS = ("reading", "writing", "maths", "communication")
BANDS = ("young", "middle", "upper")  # up to grade 2, grades 3-5, grade 6 and above


@dataclass(frozen=True)
class Skill:
    key: str
    label: str
    strand: str
    band: str
    focus: str  # what an activity for this skill should practise, in a sentence the generator reads


def _s(strand: str, band: str, items: list[tuple[str, str, str]]) -> list[Skill]:
    return [Skill(f"{strand}.{band}.{k}", label, strand, band, focus) for k, label, focus in items]


CATALOGUE: dict[tuple[str, str], list[Skill]] = {
    ("reading", "young"): _s("reading", "young", [
        ("sounds", "Sounding out short words", "blending the sounds in short, regular words (cat, sun, ship)"),
        ("sight", "Everyday words", "recognising common everyday words (the, was, said, they)"),
        ("detail", "Finding a detail in a short story", "answering a who/what/where question from a 3-4 sentence story"),
        ("feelings", "How a character feels", "saying how a character feels and what in the story shows it"),
    ]),
    ("reading", "middle"): _s("reading", "middle", [
        ("main", "Finding the main idea", "choosing what a short passage is mostly about"),
        ("evidence", "Using details as evidence", "pointing to the sentence that shows something is true"),
        ("infer", "Reading between the lines", "working out something the passage does not say outright"),
        ("vocab", "Word meaning from context", "working out an unfamiliar word from the sentence around it"),
    ]),
    ("reading", "upper"): _s("reading", "upper", [
        ("infer", "Reading between the lines", "drawing an inference and backing it with a quote"),
        ("purpose", "Author's purpose and point of view", "deciding why the author wrote it and what they want the reader to think"),
        ("compare", "Comparing two texts", "comparing two short passages on the same topic"),
        ("claims", "Spotting claims and evidence", "separating a claim from the evidence offered for it"),
    ]),
    ("writing", "young"): _s("writing", "young", [
        ("sentence", "Writing a complete sentence", "writing one complete sentence with a capital letter and a full stop"),
        ("describe", "Using describing words", "adding describing words (colour, size, feeling) to a sentence"),
        ("order", "First, next, last", "telling what happened first, next and last"),
    ]),
    ("writing", "middle"): _s("writing", "middle", [
        ("sentences", "Complete, varied sentences", "writing a few complete sentences that do not all start the same way"),
        ("opinion", "An opinion with a reason", "giving an opinion and at least one reason using 'because'"),
        ("paragraph", "A paragraph that stays on topic", "writing 3-4 sentences about one idea"),
        ("vivid", "Vivid description", "describing a place or moment using the senses"),
    ]),
    ("writing", "upper"): _s("writing", "upper", [
        ("paragraph", "A focused paragraph", "a topic sentence, supporting details and a closing sentence"),
        ("argument", "A claim with evidence", "making a claim and supporting it with two pieces of evidence"),
        ("edit", "Improving a draft", "improving a short draft: clearer, more precise, better ordered"),
    ]),
    ("maths", "young"): _s("maths", "young", [
        ("count", "Counting and place value to 100", "counting, comparing and tens and ones"),
        ("addsub", "Adding and subtracting within 20", "quick addition and subtraction within 20"),
        ("share", "Sharing equally", "sharing a small number of things equally between groups"),
        ("measure", "Comparing length and weight", "comparing and ordering lengths and weights"),
    ]),
    ("maths", "middle"): _s("maths", "middle", [
        ("place", "Place value and rounding", "place value to 10,000 and rounding"),
        ("times", "Multiplication facts and meaning", "multiplication facts and what multiplying means"),
        ("fractions", "Fractions and equivalence", "comparing, simplifying and adding simple fractions"),
        ("words", "Choosing the operation in word problems", "deciding which operation a short word problem needs, then solving it"),
    ]),
    ("maths", "upper"): _s("maths", "upper", [
        ("ratio", "Ratio and proportion", "simple ratios and scaling quantities"),
        ("percent", "Percentages", "percentages of a number, increase and decrease"),
        ("algebra", "Simple equations", "solving one-step and two-step equations"),
        ("reason", "Explaining a maths argument", "explaining why a maths statement is true or false"),
    ]),
    ("communication", "young"): _s("communication", "young", [
        ("retell", "Retelling a short story", "retelling a very short story in order"),
        ("ask", "Asking a question", "asking a clear question about something"),
        ("why", "Saying why you think so", "giving a reason for what you think"),
    ]),
    ("communication", "middle"): _s("communication", "middle", [
        ("explain", "Explaining your thinking", "explaining how you worked something out, step by step"),
        ("question", "Asking good questions", "asking questions that find out more, not just yes or no"),
        ("summarise", "Saying what someone said", "summarising in your own words what you heard"),
    ]),
    ("communication", "upper"): _s("communication", "upper", [
        ("persuade", "Persuading politely", "persuading someone with reasons, politely"),
        ("explain", "Explaining a process clearly", "explaining a process so a listener can follow it"),
        ("disagree", "Disagreeing respectfully", "disagreeing while staying kind and giving reasons"),
    ]),
}

BY_KEY: dict[str, Skill] = {s.key: s for skills in CATALOGUE.values() for s in skills}


def band_for(grade: int | None) -> str:
    if grade is None:
        return "middle"
    return "young" if grade <= 2 else "middle" if grade <= 5 else "upper"


def skills_for(strand: str, band: str) -> list[Skill]:
    return CATALOGUE.get((strand, band), [])


def label(skill_key: str) -> str:
    s = BY_KEY.get(skill_key)
    return s.label if s else skill_key
