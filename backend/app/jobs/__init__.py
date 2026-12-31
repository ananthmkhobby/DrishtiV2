"""
Delivery jobs: orders that arrive as a notification, are collected at one place and handed over at another, with something that happens
on the way. A job is a short list of STAGES, so a new kind of job is data (see templates.py), not new code:

  content.py    the questions (maths, science, life skills) and the real-life situations. Authored, checked, and the same for every child.
  templates.py  what a kind of job is: which shops it starts at, who it goes to, what is being carried, which questions it asks.
  engine.py     the state machine: offer -> accept -> reach pickup -> reach the corner -> reach the door -> delivered.

Nothing here calls a model: every answer is known exactly and every outcome is instant, which is what lets hundreds of children play at once.
"""
