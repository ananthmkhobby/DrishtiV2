#!/usr/bin/env python3
"""
Offline voice bake-off for the Drishti device. Run it ON THE BOARD (RK3576), ideally with the kiosk running,
so the speed and memory numbers are the ones a child would actually get.

For each voice it speaks the same 8 lines (happy, joke, excited, gentle, curious, a lesson, Indian names, short)
and records: model load time, time to speak each line, real-time factor (RTF = seconds to make / seconds of audio;
under 1.0 means it keeps up with speech, under 0.5 is comfortable), and peak memory. It writes every line as a
WAV plus an HTML page with audio players and a rating sheet, so you can LISTEN and score: melodious, Indian
accent, emotion, clarity for children. Numbers say what is possible; your ears decide what is lovely.

    python3 tts_bench.py list-voices                     # Piper's Indian and English voices (needs internet)
    python3 tts_bench.py fetch-piper en_GB-alba-medium   # downloads one voice into ./models (needs internet)
    python3 tts_bench.py run --piper models/en_GB-alba-medium.onnx --piper models/hi_IN-priyamvada-medium.onnx
    python3 tts_bench.py run --kokoro-model kokoro.onnx --kokoro-voices voices.bin --kokoro-voice af_heart
    python3 tts_bench.py run --parler                    # AI4Bharat Indic Parler-TTS: slow and large, test last
    python3 tts_bench.py run --fake                      # no models: checks the script itself works

Engines are optional: one that is not installed, or whose model is missing, is skipped with a message.
Each voice is measured in its own process so peak memory is not mixed between them.
Notes:
 - Piper has no Indian-English voice (its catalogue has en_GB and en_US only). Hindi voices reading English text
   will mispronounce it; they are included only so you can judge the Indian sound of the voice itself.
 - Piper and Kokoro cannot be told to "sound excited". Here emotion is approximated by speed and variability,
   so expect only a mild effect. Parler takes a written description of the voice and mood, so it can do more.
"""
import argparse
import csv
import html
import json
import os
import platform
import resource
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

LINES = [
    ("greeting", "happy", "Hi Asha! I'm so happy to see you! How was your day today?"),
    ("joke", "playful", "Why did the teddy bear say no to dessert? Because it was stuffed!"),
    ("praise", "excited", "Wow, you got it! That was amazing. I'm so proud of you!"),
    ("comfort", "gentle", "That's okay. Everyone makes mistakes. Let's try it together, nice and slow."),
    ("curious", "curious", "Hmm, that's a great question. Do you know why the sky looks blue?"),
    ("lesson", "calm", "Water goes up from the sea when the sun warms it. Up in the sky it cools down and turns "
                       "into tiny clouds. When the clouds get heavy, the water falls back down as rain."),
    ("names", "neutral", "Good morning Priya, Arjun and Meera! Today we will learn fractions, and then hear a "
                         "short story about a clever crow."),
    ("short", "happy", "Let's begin!"),
]

# Piper: (length_scale, noise_scale, noise_w_scale, pause between sentences in seconds).
# Smaller length = faster speech; more noise = more variation. Piper adds NO pause between sentences unless asked
# (its default is 0 s), which sounds like a machine reading, so every style sets one. Children also follow slower speech.
PIPER_STYLE = {
    "happy": (1.0, 0.80, 0.95, 0.55), "playful": (0.98, 0.85, 1.0, 0.55), "excited": (0.95, 0.85, 1.0, 0.45),
    "gentle": (1.15, 0.50, 0.60, 0.80), "curious": (1.05, 0.75, 0.90, 0.60), "calm": (1.10, 0.55, 0.70, 0.70),
    "neutral": (1.05, 0.667, 0.8, 0.60),
}
KOKORO_SPEED = {"happy": 1.05, "playful": 1.08, "excited": 1.15, "gentle": 0.88, "curious": 1.0, "calm": 0.92, "neutral": 1.0}
PARLER_MOOD = {
    "happy": "cheerful and warm", "playful": "playful and bubbly", "excited": "very excited and delighted",
    "gentle": "soft, gentle and soothing", "curious": "curious and encouraging", "calm": "calm, clear and patient",
    "neutral": "friendly and clear",
}


# ─── audio helpers ────────────────────────────────────────────────────────────

def write_wav(path: Path, samples, rate: int) -> float:
    """Save mono float samples (-1..1) as 16-bit WAV. Returns the length in seconds."""
    try:
        import numpy as np
        pcm = (np.clip(np.asarray(samples, dtype="float32"), -1, 1) * 32767).astype("<i2").tobytes()
    except ImportError:
        import array
        pcm = array.array("h", (int(max(-1.0, min(1.0, s)) * 32767) for s in samples)).tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return len(pcm) / 2 / rate


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def peak_mb() -> float:
    kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return kb / (1024 * 1024) if sys.platform == "darwin" else kb / 1024  # macOS reports bytes, Linux kilobytes


# ─── engines: each returns (speak(text, emotion, out_path) -> seconds_of_audio) ─

def engine_fake(_args, _spec):
    import math

    def speak(text, emotion, out):
        time.sleep(0.002 * len(text))  # pretend to think
        rate = 22050
        secs = 0.06 * len(text)
        return write_wav(out, [0.2 * math.sin(2 * math.pi * 220 * i / rate) for i in range(int(rate * secs))], rate)
    return speak


def engine_piper(args, spec):
    try:
        from piper_tts import PiperVoice, SynthesisConfig  # pip install piper-tts
    except ImportError:  # older releases used the name "piper"
        from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(spec)

    def speak(text, emotion, out):
        ls, ns, nw, gap = PIPER_STYLE.get(emotion, PIPER_STYLE["neutral"])
        if args.piper_pause is not None:
            gap = args.piper_pause
        with wave.open(str(out), "wb") as w:
            voice.synthesize_wav(text, w, syn_config=SynthesisConfig(
                length_scale=ls, noise_scale=ns, noise_w_scale=nw, sentence_silence=gap))
        return wav_seconds(out)
    return speak


def engine_kokoro(args, spec):
    from kokoro_onnx import Kokoro  # pip install kokoro-onnx

    model, voices, voice = spec.split("|")
    k = Kokoro(model, voices)

    def speak(text, emotion, out):
        samples, rate = k.create(text, voice=voice, speed=KOKORO_SPEED.get(emotion, 1.0), lang=args.kokoro_lang)
        return write_wav(out, samples, rate)
    return speak


def engine_parler(args, _spec):
    import torch  # pip install torch transformers soundfile git+https://github.com/huggingface/parler-tts.git
    from parler_tts import ParlerTTSForConditionalGeneration
    from transformers import AutoTokenizer

    name = "ai4bharat/indic-parler-tts"
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = ParlerTTSForConditionalGeneration.from_pretrained(name).to(dev)
    tok = AutoTokenizer.from_pretrained(name)
    dtok = AutoTokenizer.from_pretrained(model.config.text_encoder._name_or_path)

    def speak(text, emotion, out):
        desc = (f"{args.parler_speaker} speaks in clear Indian English at a moderate pace, sounding "
                f"{PARLER_MOOD.get(emotion, 'friendly')}. Very clear, close-sounding recording with no background noise.")
        d, p = dtok(desc, return_tensors="pt").to(dev), tok(text, return_tensors="pt").to(dev)
        with torch.no_grad():
            gen = model.generate(input_ids=d.input_ids, attention_mask=d.attention_mask,
                                 prompt_input_ids=p.input_ids, prompt_attention_mask=p.attention_mask)
        return write_wav(out, gen.cpu().numpy().squeeze(), model.config.sampling_rate)
    return speak


ENGINES = {"fake": engine_fake, "piper": engine_piper, "kokoro": engine_kokoro, "parler": engine_parler}


# ─── worker: measures one voice in its own process ───────────────────────────

def worker(args) -> None:
    out_dir = Path(args.out) / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {"label": args.label, "engine": args.engine, "ok": False, "rows": []}
    try:
        t0 = time.perf_counter()
        speak = ENGINES[args.engine](args, args.spec)
        result["load_s"] = time.perf_counter() - t0
        speak("Hello.", "neutral", out_dir / "_warmup.wav")  # first call is always slower: don't count it
        (out_dir / "_warmup.wav").unlink(missing_ok=True)
        for lid, emotion, text in LINES:
            times = []
            audio = 0.0
            for _ in range(args.runs):
                t = time.perf_counter()
                audio = speak(text, emotion, out_dir / f"{lid}.wav")
                times.append(time.perf_counter() - t)
            synth = sum(times) / len(times)
            result["rows"].append({"line": lid, "emotion": emotion, "chars": len(text), "audio_s": round(audio, 2),
                                   "synth_s": round(synth, 2), "rtf": round(synth / audio, 2) if audio else None})
        result["peak_mb"] = round(peak_mb())
        result["ok"] = True
    except ImportError as e:
        result["error"] = f"not installed: {e.name or e}"
    except Exception as e:  # a bad model path or engine failure must not stop the other voices being measured
        result["error"] = f"{type(e).__name__}: {e}"
    print("RESULT " + json.dumps(result))


# ─── runner ───────────────────────────────────────────────────────────────────

def label_for(engine: str, spec: str) -> str:
    base = Path(spec.split("|")[-1] if engine == "kokoro" else spec).stem if engine != "parler" else "indic-parler"
    return f"{engine}-{base}"


def run(args) -> None:
    jobs = [("piper", p) for p in args.piper]
    if args.kokoro_model:
        for v in args.kokoro_voice:
            jobs.append(("kokoro", f"{args.kokoro_model}|{args.kokoro_voices}|{v}"))
    if args.parler:
        jobs.append(("parler", ""))
    if args.fake:
        jobs.append(("fake", "fake"))
    if not jobs:
        sys.exit("Nothing to test. Give --piper MODEL, --kokoro-model/--kokoro-voices, --parler or --fake. See --help.")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for engine, spec in jobs:
        label = label_for(engine, spec)
        print(f"\n== {label}", flush=True)
        cmd = [sys.executable, __file__, "_worker", "--engine", engine, "--spec", spec, "--label", label,
               "--out", args.out, "--runs", str(args.runs), "--kokoro-lang", args.kokoro_lang,
               "--parler-speaker", args.parler_speaker]
        if args.piper_pause is not None:
            cmd += ["--piper-pause", str(args.piper_pause)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")), None)
        if not line:
            res = {"label": label, "engine": engine, "ok": False, "rows": [], "error": (p.stderr.strip().splitlines() or ["crashed (out of memory?)"])[-1]}
        else:
            res = json.loads(line[7:])
        results.append(res)
        print("   " + (f"ok, peak {res['peak_mb']} MB" if res["ok"] else f"SKIPPED: {res['error']}"), flush=True)

    report(results, out)


def verdict(res) -> str:
    rtfs = [r["rtf"] for r in res["rows"] if r["rtf"] is not None]
    if not rtfs:
        return "-"
    worst, mean = max(rtfs), sum(rtfs) / len(rtfs)
    speed = "comfortable" if worst < 0.5 else "keeps up" if worst < 1.0 else "too slow live (pre-render only)"
    mem = " | memory heavy (>600 MB)" if res.get("peak_mb", 0) > 600 else ""
    return f"{speed}{mem}; mean RTF {mean:.2f}"


def report(results, out: Path) -> None:
    with open(out / "results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["voice", "line", "emotion", "chars", "audio_s", "synth_s", "rtf", "load_s", "peak_mb"])
        for r in results:
            for row in r["rows"]:
                w.writerow([r["label"], row["line"], row["emotion"], row["chars"], row["audio_s"], row["synth_s"],
                            row["rtf"], round(r.get("load_s", 0), 1), r.get("peak_mb")])
    with open(out / "rating_sheet.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["voice", "line", "melodious_1to5", "indian_accent_1to5", "emotion_1to5", "clear_for_kids_1to5", "notes"])
        for r in results:
            for row in r["rows"]:
                w.writerow([r["label"], row["line"], "", "", "", "", ""])

    host = f"{platform.machine()} · {platform.system()} · {os.cpu_count()} cores · python {platform.python_version()}"
    lines = [f"# Voice bake-off\n\n{host}\n", "| Voice | Load (s) | Mean RTF | Worst RTF | Peak MB | Verdict |", "|---|---|---|---|---|---|"]
    for r in results:
        if not r["ok"]:
            lines.append(f"| {r['label']} | - | - | - | - | skipped: {r['error']} |")
            continue
        rt = [x["rtf"] for x in r["rows"] if x["rtf"] is not None]
        lines.append(f"| {r['label']} | {r['load_s']:.1f} | {sum(rt) / len(rt):.2f} | {max(rt):.2f} | {r['peak_mb']} | {verdict(r)} |")
    lines.append("\nRTF = seconds to make the speech / seconds of speech. Under 1.0 it keeps up live; under 0.5 is comfortable.")
    (out / "summary.md").write_text("\n".join(lines) + "\n")

    cards = []
    for r in results:
        if not r["ok"]:
            continue
        items = "".join(
            f"<tr><td>{html.escape(x['line'])}<br><small>{html.escape(x['emotion'])} · {x['synth_s']}s to make · RTF {x['rtf']}</small></td>"
            f"<td><audio controls preload='none' src='{html.escape(r['label'])}/{x['line']}.wav'></audio></td></tr>" for x in r["rows"])
        cards.append(f"<h2>{html.escape(r['label'])}</h2><p>{html.escape(verdict(r))} · peak {r['peak_mb']} MB</p><table>{items}</table>")
    (out / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>Drishti voice bake-off</title>"
        "<style>body{font:16px system-ui;max-width:760px;margin:2rem auto;padding:0 1rem}td{padding:.4rem .8rem;border-bottom:1px solid #ddd}</style>"
        "<h1>Drishti voice bake-off</h1><p>Listen, then fill in <b>rating_sheet.csv</b>: melodious, Indian accent, emotion, clarity for children (1-5).</p>"
        + "".join(cards))

    print("\n" + "\n".join(lines))
    print(f"\nListen: open {out}/index.html in a browser (copy the folder to your computer if the board has no speaker).")
    print(f"Also written: {out}/summary.md, results.csv, rating_sheet.csv")


# ─── helpers that need the internet ──────────────────────────────────────────

CATALOGUE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def catalogue() -> dict:
    with urllib.request.urlopen(CATALOGUE + "voices.json", timeout=30) as r:
        return json.load(r)


def list_voices() -> None:
    d = catalogue()
    print("Indian-language voices (none is Indian-accented English):")
    for k, v in sorted(d.items()):
        if v["language"]["code"].endswith("_IN"):
            print(f"  {k:32} {v['language']['name_english']:10} {v.get('num_speakers')} speaker(s)")
    print("\nEnglish voices:")
    for k, v in sorted(d.items()):
        if v["language"]["family"] == "en":
            print(f"  {k:36} {v['language']['code']}  {v['quality']}")


def fetch_piper(key: str, dest: str) -> None:
    d = catalogue()
    if key not in d:
        sys.exit(f"Unknown voice {key!r}. Run: python3 tts_bench.py list-voices")
    Path(dest).mkdir(parents=True, exist_ok=True)
    for path in d[key]["files"]:
        if path.endswith((".onnx", ".onnx.json")):
            target = Path(dest) / Path(path).name
            print(f"downloading {target.name} ...")
            urllib.request.urlretrieve(CATALOGUE + path, target)
    print(f"done: {dest}/{key}.onnx")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-voices")
    f = sub.add_parser("fetch-piper")
    f.add_argument("key")
    f.add_argument("--dir", default="models")
    for name in ("run", "_worker"):
        r = sub.add_parser(name)
        r.add_argument("--piper", action="append", default=[], metavar="MODEL.onnx")
        r.add_argument("--kokoro-model")
        r.add_argument("--kokoro-voices")
        r.add_argument("--kokoro-voice", action="append", default=[] if name == "run" else None)
        r.add_argument("--kokoro-lang", default="en-us")
        r.add_argument("--piper-pause", type=float, default=None, help="seconds between sentences, overrides the per-emotion value")
        r.add_argument("--parler", action="store_true")
        r.add_argument("--parler-speaker", default="A warm, friendly young Indian woman")
        r.add_argument("--fake", action="store_true")
        r.add_argument("--out", default="tts-bench-results")
        r.add_argument("--runs", type=int, default=2, help="times each line is spoken, to average")
        if name == "_worker":
            r.add_argument("--engine")
            r.add_argument("--spec")
            r.add_argument("--label")
    a = ap.parse_args()
    if a.cmd == "list-voices":
        list_voices()
    elif a.cmd == "fetch-piper":
        fetch_piper(a.key, a.dir)
    elif a.cmd == "_worker":
        worker(a)
    else:
        if a.kokoro_model and not (a.kokoro_voices and a.kokoro_voice):
            sys.exit("--kokoro-model needs --kokoro-voices FILE and at least one --kokoro-voice NAME")
        run(a)


if __name__ == "__main__":
    main()
