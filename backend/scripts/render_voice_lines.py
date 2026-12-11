"""Render the buddy's fixed lines to MP3 with OpenAI text-to-speech, once, so they play offline.

    python scripts/render_voice_lines.py            # render new or changed lines
    python scripts/render_voice_lines.py --force    # redo everything
    python scripts/render_voice_lines.py --dry-run  # list what would be rendered, no network, no cost

Reads frontend/src/lib/voiceLines.json (the same file the app uses) and writes frontend/public/voice/<id>.mp3.
A line is re-rendered only when its text, mood, voice or style changed. Needs OPENAI_API_KEY (environment or
backend/.env). Run it on a development machine, then ship the mp3 files with the frontend: the device itself
never calls OpenAI for these lines.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "frontend/src/lib/voiceLines.json"
OUT = ROOT / "frontend/public/voice"
STATE = ".rendered.json"
MODEL = "gpt-4o-mini-tts"


def load_manifest(path: Path = MANIFEST) -> dict:
    data = json.loads(path.read_text())
    ids = [ln["id"] for ln in data["lines"]]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate line ids in voiceLines.json")
    for ln in data["lines"]:
        if not re.fullmatch(r"[a-z0-9_]+", ln["id"]):
            raise ValueError(f"bad id {ln['id']!r}: use lowercase letters, digits and underscores")
        if ln["mood"] not in data["moods"]:
            raise ValueError(f"line {ln['id']!r} uses unknown mood {ln['mood']!r}")
        if not ln["text"].strip():
            raise ValueError(f"line {ln['id']!r} has no text")
    return data


def instructions(data: dict, line: dict) -> str:
    return f"{data['style']} {data['moods'][line['mood']]}"


def fingerprint(data: dict, line: dict) -> str:
    raw = json.dumps([MODEL, data["voice"], instructions(data, line), line["text"]])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def pending(data: dict, out: Path, force: bool = False) -> list[dict]:
    state_file = out / STATE
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    return [
        ln for ln in data["lines"]
        if force or state.get(ln["id"]) != fingerprint(data, ln) or not (out / f"{ln['id']}.mp3").exists()
    ]


def api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "")
    env = ROOT / "backend/.env"
    if not key and env.exists():
        m = re.search(r"^OPENAI_API_KEY=(.+)$", env.read_text(), re.M)
        key = m.group(1).strip().strip("'\"") if m else ""
    return key


def synthesize(key: str, data: dict, line: dict) -> bytes:
    body = json.dumps({
        "model": MODEL, "voice": data["voice"], "input": line["text"],
        "instructions": instructions(data, line), "response_format": "mp3",
    }).encode()
    req = urllib.request.Request(
        "https://api.openai.com/v1/audio/speech", body,
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)

    data = load_manifest()
    todo = pending(data, args.out, args.force)
    print(f"{len(todo)} of {len(data['lines'])} lines to render (voice {data['voice']})")
    if args.dry_run or not todo:
        for ln in todo:
            print(f"  would render {ln['id']} [{ln['mood']}]: {ln['text']}")
        return 0
    key = api_key()
    if not key:
        print("OPENAI_API_KEY is not set (environment or backend/.env)", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    state_file = args.out / STATE
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    for ln in todo:
        try:
            audio = synthesize(key, data, ln)
        except urllib.error.HTTPError as e:
            print(f"  FAILED {ln['id']}: HTTP {e.code}", file=sys.stderr)
            return 1
        except OSError as e:
            print(f"  FAILED {ln['id']}: {e}", file=sys.stderr)
            return 1
        (args.out / f"{ln['id']}.mp3").write_bytes(audio)
        state[ln["id"]] = fingerprint(data, ln)
        state_file.write_text(json.dumps(state, indent=1, sort_keys=True))  # saved per line: a failure keeps progress
        print(f"  ok {ln['id']} ({len(audio) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
