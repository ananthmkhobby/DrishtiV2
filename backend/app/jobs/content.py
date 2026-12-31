"""
What a delivery teaches. Two banks, both written by hand and reviewed for correctness and safety:

  QUESTIONS   multiple choice, in three age bands, about science (how things behave) and life skills (what a sensible person does).
  SITUATIONS  small real-life moments on the way (a red signal, too much change, a stranger asking questions). No wrong answer ends the
              job or shames the child: each option gets its own kind feedback, and the best one is always explained.

Maths is not here: it comes from the Market Day generators, so deliveries feed the same adaptive skill levels.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

BANDS = ("young", "middle", "upper")


@dataclass(frozen=True)
class Q:
    topic: str
    bands: tuple[str, ...]
    subject: str  # science | life
    text: str
    right: str
    wrong: tuple[str, str]
    hint1: str
    hint2: str
    explain: str


QUESTIONS: tuple[Q, ...] = (
    # ── keeping hot food warm ──
    Q("hot", ("young",), "science", "The {item} are hot. How do you keep them warm on the walk?",
      "Keep them in a box with a lid on.", ("Open the box so they get fresh air.", "Put them in the fridge."),
      "Hot food loses its warmth to the air around it.", "What could you put around the food to hold the warmth in?",
      "A lid keeps the warm air in, so the food stays hot for longer."),
    Q("hot", ("middle", "upper"), "science", "The {item} are hot. Why do we carry them in a closed steel box?",
      "The box stops the heat escaping, so they stay warm.", ("The box makes extra heat for the samosas.", "Hot food stays hot by itself, whatever you do."),
      "Heat moves from hot things into cooler air.", "A closed box traps the warm air around the food and slows that down.",
      "Heat spreads out from hot food into the cooler air. A closed box slows that down, so the food stays warm longer."),
    # ── cold things melt ──
    Q("cold", ("young",), "science", "Why does ice cream melt when it is sunny?",
      "The sun's heat warms it up.", ("Because ice cream is sweet.", "Because ice cream is white."),
      "Think about what the sun gives us.", "Heat makes cold things warmer.", "The sun gives out heat. When ice cream gets warm, it melts."),
    Q("cold", ("middle", "upper"), "science", "You have to carry the {item} for ten minutes on a sunny day. What helps most?",
      "An insulated bag, and walking in the shade.", ("Holding the cup tightly in your hand.", "A black plastic bag in the sun."),
      "Heat is what melts cold treats. How can you give them less heat?", "Shade means less heat. An insulated bag slows the heat down too.",
      "Heat from the sun and the air melts ice cream. Shade gives it less heat, and an insulated bag slows the heat getting in."),
    # ── plants ──
    Q("plants", ("young",), "science", "Which part of a plant drinks water from the soil?",
      "The roots", ("The flowers", "The leaves' edges"), "It is the part underground.", "Roots grow down into the soil.",
      "Roots take in water and tiny bits of food from the soil, and hold the plant in place."),
    Q("plants", ("middle", "upper"), "science", "Flowers and plants are living things. What do plants need to stay healthy?",
      "Sunlight, water and air", ("Only water and darkness", "Sweets, water and music"), "Think about what makes a plant grow.", "Leaves use light and air, roots use water.",
      "Plants use sunlight, water and air to make their own food, so they need all three."),
    # ── paper and water ──
    Q("paper", ("young", "middle"), "science", "It might rain. Why do we put the {item} in a plastic bag?",
      "Paper soaks up water and the pages get spoiled.", ("Plastic makes books taller.", "Books need rain to grow."),
      "What happens to paper when it gets wet?", "Wet paper goes soft and the ink can run.", "Paper soaks up water, so wet pages tear and the writing smudges. Plastic keeps the rain out."),
    # ── germs and warmth ──
    Q("germs", ("young",), "science", "Where should the {item} be kept on the walk?",
      "In a cool bag, out of the sun.", ("In the sun, so it stays fresh.", "On a hot wall."),
      "Milk likes to stay cool.", "Warm places make milk go bad faster.", "Milk goes bad quickly when it is warm, so keep it cool."),
    Q("germs", ("middle", "upper"), "science", "Milk and fish go bad fast on a hot day. Why?",
      "Tiny germs grow much faster when it is warm.", ("The sun drinks the milk.", "Cold things need more air."),
      "Something very small lives in food and likes warmth.", "Germs multiply faster in the warm, which spoils food.",
      "Germs grow faster when it is warm, and that is what spoils food. Keeping it cool keeps it fresh."),
    # ── fragile things ──
    Q("fragile", ("young", "middle"), "science", "You carry a tray of eggs. How do you hold it?",
      "Flat, with two hands, walking slowly.", ("Swinging it as you walk.", "With heavy things stacked on top."),
      "Eggshells are thin and crack easily.", "Keep it steady and level.", "Shells crack with bumps and weight, so carry eggs level and gently."),
    # ── wheels ──
    Q("wheels", ("middle", "upper"), "science", "A sack is too heavy to lift. What makes it easier to move to the shop?",
      "Putting it on a trolley with wheels.", ("Dragging it along the ground.", "Holding it above your head."),
      "Something rolls much more easily than it slides.", "Wheels roll, so there is less rubbing against the ground.",
      "Rubbing (friction) makes dragging hard. Wheels roll instead, so heavy loads move with much less effort."),
    # ── medicine safety ──
    Q("medicine", ("young", "middle", "upper"), "life", "Before you hand over the medicine, what should you check?",
      "That the name on the label is the person you are giving it to.", ("That it looks pretty.", "What is inside, by opening it."),
      "Medicine is made for one particular person.", "Labels have a name for a reason.", "Medicine is for the person named on it. Never open it, and always check it is going to the right person."),
    Q("medicine", ("middle", "upper"), "life", "A small child wants to taste the medicine you are carrying. What do you do?",
      "Say no kindly and keep it out of their reach.", ("Let them have a tiny bit.", "Put it down where they can see it."),
      "Medicine can hurt people who should not take it.", "Children must never take medicine that is not theirs.", "Medicine can be dangerous for anyone it was not meant for. Politely keep it away from children."),
    # ── clean food ──
    Q("hygiene", ("young", "middle", "upper"), "life", "You are carrying sweets for a customer. What keeps them clean?",
      "Keep the box closed, and your hands clean.", ("Taste one to check they are fresh.", "Put the box on the ground to rest."),
      "Food can pick up dirt and germs very easily.", "Closed box, clean hands.", "A closed box and clean hands keep dirt and germs off food that someone else will eat."),
    # ── finding the way ──
    Q("address", ("young", "middle", "upper"), "life", "The label says the house is on a different street from the one you are on. What do you do?",
      "Read the street signs and walk to the street on the label.", ("Knock on any door here.", "Leave it on the pavement."),
      "Streets have names on signs at the corners.", "Match the name on the label with the signs.", "Street signs tell you where you are. Checking them is the surest way to find the right address."),
    # ── being on time ──
    Q("time", ("middle", "upper"), "life", "The customer needs the order in 5 minutes but the walk takes 8. What is best?",
      "Walk quickly but safely, and say sorry for the wait.", ("Run across the road to save time.", "Stop for a chat first."),
      "Being safe matters more than being quick.", "Being late is fixed by being honest, not by taking risks.", "A late order can be forgiven if you are polite and safe. A risk on the road cannot be undone."),
    # ── care and teamwork ──
    Q("books", ("young", "middle", "upper"), "life", "Library books belong to everyone. How do you carry them?",
      "Carefully, so the pages and covers do not bend.", ("Folded in half to fit your pocket.", "Dropped into any bag."),
      "Many people will read these books after you.", "Keep them flat and safe.", "Shared things stay good for everyone when each person looks after them."),
    Q("sport", ("middle", "upper"), "life", "Your team has lost a match and a friend is upset. What helps most?",
      "Say 'Well played, let's practise together.'", ("Say it was all their fault.", "Walk away without a word."),
      "Think about how you would like to be spoken to.", "Kind words help a team do better next time.", "Encouragement helps people try again. Blame only makes things worse."),
)


TOPIC_SUBJECT = {q.topic: q.subject for q in QUESTIONS}


def pick_question(topic: str, band: str, rng: random.Random, item: str = "goods", learner=None):
    """A question for a topic, about the thing being carried, with its options shuffled: (text, options, right_index, hint1, hint2, explain, subject).
    With a learner model it picks the best fit for that child (within a band of their working band) that they have not just met; without one, from the age band."""
    on_topic = [q for q in QUESTIONS if q.topic == topic]
    if learner is not None and on_topic:
        from app.learner import selector
        from app.services import skills

        eb = skills.BANDS.index(learner.band(band, "science" if on_topic[0].subject == "science" else "life"))
        pool = [q for q in on_topic if abs(selector.q_level(q) - 1 - eb) <= 1] or on_topic
        q = selector.pick_q(learner, on_topic[0].subject, pool, rng, item)
    else:
        pool = [q for q in on_topic if band in q.bands] or on_topic or list(QUESTIONS)
        q = rng.choice(pool)
    options = [q.right, *q.wrong]
    rng.shuffle(options)
    return q.text.replace("{item}", item), options, options.index(q.right), q.hint1, q.hint2, q.explain, q.subject


# ─── real-life situations ───────────────────────────────────────────────────

@dataclass(frozen=True)
class Option:
    text: str
    score: int  # 2 best, 1 acceptable, 0 not a good idea. Never shown as a mark: only as kind feedback.
    feedback: str


@dataclass(frozen=True)
class Situation:
    id: str
    title: str
    scene: str
    options: tuple[Option, Option, Option]
    lesson: str
    skill: str  # safety | honesty | respect | decision | time | care
    bands: tuple[str, ...] = BANDS


SITUATIONS: tuple[Situation, ...] = (
    Situation("red_signal", "A red signal", "You reach a crossing. The signal shows the red man and the road looks empty. You are a little late.",
              (Option("Wait for the green man, then cross.", 2, "Yes. Roads can surprise you, and a safe delivery beats a fast one."),
               Option("Find the zebra crossing a little further on.", 1, "A zebra crossing is safer than none, but here the signal is right there. Waiting for the green man is best."),
               Option("Hold the parcel tight and cross now.", 0, "It looked empty, but cars and bikes can appear very fast. Always wait for the signal.")),
              "Wait for the signal. Being late is fixable. An accident is not.", "safety"),
    Situation("extra_change", "Too much change", "The shopkeeper hands you ₹20 more change than you should have got.",
              (Option("Tell them and give it back.", 2, "Honest and fair. Shopkeepers remember people they can trust."),
               Option("Ask a friend what to do first.", 1, "Asking is fine, but you already know the answer: it isn't yours."),
               Option("Keep it quietly.", 0, "That money belongs to the shop. Keeping it would be taking something that is not yours.")),
              "If something isn't yours, give it back, even when nobody would know.", "honesty"),
    Situation("stranger", "A stranger asks", "A person you don't know stops you and says, 'I'm the customer! Give me the parcel, and tell me your name and where you live.'",
              (Option("Say politely that you only deliver at the address on the label, and keep walking.", 2, "Well done. Parcels go to the address on the label, and your name and home are private."),
               Option("Walk away without saying anything.", 1, "That keeps you safe. A short polite sentence is even better, so they know why."),
               Option("Tell them your name and where you live.", 0, "Never share where you live with someone you don't know, even if they seem friendly.")),
              "Keep personal details private, and deliver only to the address you were given.", "safety"),
    Situation("rain", "Rain!", "Big raindrops begin to fall. Your parcel should not get wet.",
              (Option("Cover it and shelter under a shop roof until it eases.", 2, "Good thinking. Dry parcels and a dry you."),
               Option("Walk faster and hope for the best.", 1, "You might stay dry, but you might not. Sheltering for a minute is safer for the parcel."),
               Option("Put it on the ground and wait beside it.", 0, "The ground is wet, and a parcel on its own can be lost. Keep it with you and cover it.")),
              "Look after what you carry: protect it from the weather.", "care"),
    Situation("dog", "A barking dog", "A dog behind a gate ahead starts barking loudly.",
              (Option("Stay calm, walk on slowly and keep away from the gate.", 2, "Exactly. Dogs usually calm down when you stay calm and give them space."),
               Option("Stop and stand still where you are.", 1, "Standing still is better than running, but moving calmly away from the gate is best."),
               Option("Run as fast as you can.", 0, "Running can make a dog chase you. Walk calmly and keep your distance.")),
              "Stay calm around animals and give them space.", "safety"),
    Situation("spill", "A little spill", "The bag brushes a wall and a little of the food spills.",
              (Option("Tell the customer honestly what happened, and say sorry.", 2, "That is the grown-up thing to do. Honest mistakes are forgiven far more easily."),
               Option("Hand it over and say nothing.", 1, "They will notice. Telling them first is kinder and builds trust."),
               Option("Say the shop packed it badly.", 0, "That isn't true, and blaming someone else makes things worse.")),
              "Own up to mistakes. It is the quickest way to put things right.", "honesty"),
    Situation("peek", "Can I try one?", "A friend sees your box and says, 'Open it! Let's try one!'",
              (Option("Say no: it belongs to the customer, and you will share your own snack later.", 2, "Good. What you carry belongs to someone else, and you offered your own instead."),
               Option("Say 'maybe later'.", 1, "That leaves the question open. A clear, friendly no is easier for everyone."),
               Option("Take just one.", 0, "Even one is taking something that isn't yours.")),
              "What you are trusted to carry is not yours to open or share.", "respect"),
    Situation("puddle", "A wet patch", "There is a big wet patch on the pavement near the corner.",
              (Option("Walk around it slowly.", 2, "Yes. Slippery ground is how people fall."),
               Option("Jump over it carrying the box.", 1, "You might make it, but if you slip you drop the order and get hurt. Going around is easy."),
               Option("Run straight through.", 0, "Running on a wet surface is a good way to slip.")),
              "Slow down where the ground is slippery.", "safety"),
    Situation("crowd", "A busy pavement", "The pavement is crowded with people.",
              (Option("Keep the parcel close, walk carefully and say 'excuse me'.", 2, "Polite and safe. People move aside for someone who asks nicely."),
               Option("Wait until it clears.", 1, "Fine if you have time, but a polite 'excuse me' often works faster."),
               Option("Push through quickly.", 0, "Pushing can hurt people and drop your parcel.")),
              "Be polite in a crowd and keep your things close.", "respect"),
    Situation("late", "Where are you?", "The customer says, 'Where are you? I'm waiting!' You are three minutes away.",
              (Option("Say politely, 'I'm three minutes away. Sorry for the wait.'", 2, "Clear and polite. Customers are much happier when they know."),
               Option("Say nothing and walk faster.", 1, "Walking faster is fine. A sentence to the customer is better."),
               Option("Run, even across the road.", 0, "No order is worth a risk on the road.")),
              "Tell people honestly and politely when you will be late.", "time", ("middle", "upper")),
    Situation("lost_phone", "A lost phone", "You see a phone lying on the ground near the bus stop.",
              (Option("Give it to a shopkeeper nearby, and say where you found it.", 2, "Perfect. The owner will probably come back to the shops to ask."),
               Option("Leave it where it is.", 1, "Someone else might pick it up and keep it. Handing it in is better."),
               Option("Keep it.", 0, "It isn't yours. Someone is probably worried about it right now.")),
              "Return what you find, to a place its owner will look.", "honesty", ("middle", "upper")),
    Situation("neighbour", "Not home", "Nobody answers the door. A neighbour says, 'Give it to me, I'll pass it on.'",
              (Option("Thank them, and check with the shop before handing it over.", 2, "Sensible. The shop knows what the customer would like you to do."),
               Option("Give it to the neighbour.", 1, "They might be perfectly honest, but the customer didn't agree to that."),
               Option("Leave it at the gate.", 0, "An unattended parcel can be taken or spoiled.")),
              "Hand things only to the person they are for, unless they have said otherwise.", "decision", ("middle", "upper")),
)
SITUATION_BY_ID = {s.id: s for s in SITUATIONS}


def pick_situation(band: str, rng: random.Random, avoid: str | None = None) -> Situation:
    pool = [s for s in SITUATIONS if band in s.bands and s.id != avoid] or list(SITUATIONS)
    return rng.choice(pool)
