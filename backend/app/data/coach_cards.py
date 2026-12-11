"""
Guardian coaching for the misconceptions in misconception_seed.py: one question a guardian can ask (it makes the
child explain, never tells them the answer) and a two-minute thing to do at home with objects in the house.
Written for a guardian who may not know the topic. Codes without an entry get GENERIC.
"""

GENERIC = (
    "Ask: \"Show me how you got this step. What did you do first?\" Then just listen. Don't correct yet.",
    "Have them explain the step out loud to a toy or to you as if you were the student. Mistakes usually show up when they say it.",
)

# code: (what to ask, what to try at home)
CARDS: dict[str, tuple[str, str]] = {
    "M-NUM-01": ("Ask: \"What happens to the 10 when 7 + 8 makes 15?\"",
                 "Use 10 coins as one 'bundle'. Add 47 + 58 with bundles of ten and loose coins."),
    "M-NUM-02": ("Ask: \"Which number is bigger here? Which one are you taking away from?\"",
                 "Take 28 pennies away from 52 using ten-bundles. Open a bundle when the ones aren't enough."),
    "M-NUM-03": ("Ask: \"What does the equals sign mean to you? Could it also point backwards?\"",
                 "Put two plates of the same weight of snacks on a table: '3 + 4 =' and '= 5 + 2'. Both sides are the same amount."),
    "M-NUM-04": ("Ask: \"If I share 1 pizza between half a person, does each get more or less?\"",
                 "Cut a paper in halves, then ask how many halves fit in 3 papers. Division can make bigger."),
    "M-FRAC-01": ("Ask: \"If you eat half a pizza and then a third of a pizza, is the denominator still how many slices there are?\"",
                  "Cut a paper into halves and another into thirds. Then fold both into sixths and add the pieces."),
    "M-FRAC-02": ("Ask: \"Would you rather have 1/8 or 1/3 of a chocolate bar? Why?\"",
                  "Draw two same-size bars. Cut one in 8 pieces, one in 3, and shade one piece of each."),
    "M-DEC-01": ("Ask: \"Which is more money, Rs 0.35 or Rs 0.4?\"",
                 "Line up 0.35 and 0.4 as 35 and 40 hundredths with coins or a ruler in millimetres."),
    "M-GEO-02": ("Ask: \"Do you walk around the garden or cover it with grass?\"",
                 "Walk around the edge of a table with string (perimeter). Cover the top with sticky notes (area)."),
    "M-ALG-01": ("Ask: \"Can you put 3 apples and 2 bananas together as 5 of the same thing?\"",
                 "Use two kinds of coins. 3 x and 2 y can't be merged, but 3 x and 2 x can."),
    "M-ALG-03": ("Ask: \"What did you do to both sides to move that number?\"",
                 "Use a balance of two plates with equal snacks. Whatever you remove from one side, remove from the other."),
    "P-FORCE-02": ("Ask: \"What do you think happens if you drop a pen and a heavy book together?\"",
                   "Drop a sheet of paper and a crumpled ball of the same paper. Then drop the paper on top of a book."),
    "C-BAL-01": ("Ask: \"Can I change what a thing is made of, or only how many of it I have?\"",
                 "Build H2O from 2 white and 1 red lego. To make more water, use more sets, don't swap in bricks."),
    "S-PLANT-01": ("Ask: \"Where did the tree's wood come from? Did the pot get lighter?\"",
                   "Plant a bean in a cup of soil and weigh the soil before and after it grows."),
    "S-EARTH-01": ("Ask: \"If summer came from being closer to the Sun, why is it winter in Australia while it is summer here?\"",
                   "Shine a torch on a tilted ball in a dark room and see where the light is strongest."),
    "S-ENERGY-01": ("Ask: \"Where did the energy of the moving ball go when it stopped?\"",
                    "Rub your hands together. The movement didn't vanish, it turned into warmth."),
    "L-SPELL-01": ("Ask: \"Say the word slowly. Which sounds can you hear? Which part is tricky?\"",
                   "Look, cover, write, check: look at the word for 5 seconds, cover it, write it, then compare. Repeat on 3 days."),
    "L-GRAM-01": ("Ask: \"Who or what is doing the action? One or more than one?\"",
                  "Read the sentence aloud, circle the doer, and test 'he/she/it' vs 'they' before the verb."),
    "L-PUNC-01": ("Ask: \"Can you say 'it is' in place of that word? Does it still make sense?\"",
                  "Swap the word for 'it is'. If it works, it needs the apostrophe."),
    "L-COMP-01": ("Ask: \"Which words in the question tell you what to look for? Can you answer in your own words?\"",
                  "Cover the passage and answer from memory first, then check with the page."),
}


def card_for(code: str) -> tuple[str, str]:
    return CARDS.get(code, GENERIC)
