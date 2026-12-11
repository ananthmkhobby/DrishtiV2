"""The recorded-voice manifest and the script that renders it (no network: synthesis is faked)."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/render_voice_lines.py"
spec = importlib.util.spec_from_file_location("render_voice_lines", SCRIPT)
rvl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rvl)


def squash(s: str) -> str:  # same rule as frontend/src/lib/voiceLines.ts
    return re.sub(r"\s+", " ", s).strip().lower()


def test_shipped_manifest_is_valid():
    data = rvl.load_manifest()
    texts = [squash(l["text"]) for l in data["lines"]]
    assert len(texts) == len(set(texts)), "two lines with the same words would collide in the app's lookup"
    assert data["lines"]


def test_every_manifest_line_has_a_recording_shipped():
    data = rvl.load_manifest()
    missing = [l["id"] for l in data["lines"] if not (rvl.OUT / f"{l['id']}.mp3").exists()]
    assert not missing, f"run scripts/render_voice_lines.py: missing {missing}"


@pytest.mark.parametrize("patch,msg", [
    (lambda d: d["lines"].append(dict(d["lines"][0])), "duplicate"),
    (lambda d: d["lines"][0].update(id="Bad-Id"), "bad id"),
    (lambda d: d["lines"][0].update(mood="furious"), "unknown mood"),
    (lambda d: d["lines"][0].update(text="  "), "no text"),
])
def test_bad_manifest_is_rejected(tmp_path, patch, msg):
    data = json.loads(rvl.MANIFEST.read_text())
    patch(data)
    p = tmp_path / "m.json"
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=msg):
        rvl.load_manifest(p)


def test_render_only_what_changed(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(rvl, "synthesize", lambda key, data, line: calls.append(line["id"]) or b"mp3")
    monkeypatch.setattr(rvl, "api_key", lambda: "test-key")
    n = len(rvl.load_manifest()["lines"])

    assert rvl.main(["--out", str(tmp_path)]) == 0
    assert len(calls) == n and (tmp_path / "wake.mp3").read_bytes() == b"mp3"

    calls.clear()
    assert rvl.main(["--out", str(tmp_path)]) == 0
    assert calls == [], "unchanged lines must not be paid for again"

    (tmp_path / "wake.mp3").unlink()
    assert rvl.main(["--out", str(tmp_path)]) == 0
    assert calls == ["wake"], "a missing file is re-rendered"

    calls.clear()
    assert rvl.main(["--out", str(tmp_path), "--force"]) == 0
    assert len(calls) == n


def test_changed_text_or_mood_triggers_rerender():
    data = rvl.load_manifest()
    line = dict(data["lines"][0])
    base = rvl.fingerprint(data, line)
    assert rvl.fingerprint(data, {**line, "text": line["text"] + "!"}) != base
    other = next(m for m in data["moods"] if m != line["mood"])
    assert rvl.fingerprint(data, {**line, "mood": other}) != base
    assert rvl.fingerprint({**data, "voice": "shimmer"}, line) != base


def test_no_key_fails_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(rvl, "api_key", lambda: "")
    monkeypatch.setattr(rvl, "synthesize", lambda *a: pytest.fail("must not call the API without a key"))
    assert rvl.main(["--out", str(tmp_path)]) == 1


def test_dry_run_makes_no_calls_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(rvl, "synthesize", lambda *a: pytest.fail("dry run must not call the API"))
    assert rvl.main(["--out", str(tmp_path), "--dry-run"]) == 0
    assert list(tmp_path.iterdir()) == []


def test_failed_line_keeps_earlier_progress(tmp_path, monkeypatch):
    seen = []

    def flaky(key, data, line):
        if len(seen) == 2:
            raise OSError("network down")
        seen.append(line["id"])
        return b"mp3"

    monkeypatch.setattr(rvl, "synthesize", flaky)
    monkeypatch.setattr(rvl, "api_key", lambda: "k")
    assert rvl.main(["--out", str(tmp_path)]) == 1
    saved = json.loads((tmp_path / rvl.STATE).read_text())
    assert set(saved) == set(seen) and len(saved) == 2
