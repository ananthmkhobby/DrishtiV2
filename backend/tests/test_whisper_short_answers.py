"""A spoken one-word answer must survive the transcript filters (whisper_service.py)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from app.services import whisper_service


def _whisper_says(text, avg_logprob, no_speech_prob=0.2):
    seg = SimpleNamespace(id=0, start=1.0, end=1.6, text=f" {text}",
                          avg_logprob=avg_logprob, no_speech_prob=no_speech_prob)
    resp = SimpleNamespace(text=text, segments=[seg], language="english", duration=2.6)

    class Client:
        def __init__(self, **_):
            async def create(**__):
                return resp
            self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=create))
    return patch("openai.AsyncOpenAI", Client)


def _run(**kw):
    result = whisper_service.transcribe(b"RIFF", "answer.wav", "key", min_duration_sec=0.5, **kw)
    return asyncio.run(result).text


def test_a_short_answer_is_kept_with_the_spoken_answer_cut_and_dropped_with_the_lecture_cut():
    with _whisper_says("11.", avg_logprob=-1.2):
        assert _run() == ""
        assert _run(min_avg_logprob=-1.5) == "11."


def test_silence_is_still_dropped_with_the_spoken_answer_cut():
    with _whisper_says("you", avg_logprob=-0.5, no_speech_prob=0.95):
        assert _run(min_avg_logprob=-1.5) == ""
