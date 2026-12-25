#!/usr/bin/env python3
"""Turn each edition's spoken brief into an MP3 with Kokoro (an open-source neural voice, Apache 2.0).

Runs in GitHub Actions (see .github/workflows/audio.yml). For every editions/YYYY-MM-DD.json that has a
"brief", it writes editions/YYYY-MM-DD.mp3 and records it in editions/audio.json, which the page reads to
know which editions have audio. An edition is only re-recorded when its spoken text (or the voice) changes.
"""
import datetime, glob, hashlib, json, os, re, subprocess, sys, tempfile

VOICE = os.environ.get("KOKORO_VOICE", "bf_emma")   # British: bf_emma, bf_isabella, bm_george, bm_fable
SPEED = float(os.environ.get("KOKORO_SPEED", "1.0"))
MANIFEST = "editions/audio.json"
RATE = 24000
_pipes = {}


def synth(text, wav):
    import numpy as np, soundfile as sf
    import torch
    # Newer PyTorch builds dropped torch.jit.script. spaCy loads every installed plugin while misaki builds its
    # English model, and one of them (curated-transformers) still decorates functions with it, which crashed the
    # recording from 17 December 2026. We never use TorchScript, so a pass-through decorator is enough.
    if not hasattr(torch.jit, "script"):
        torch.jit.script = lambda fn=None, *a, **k: fn if fn is not None else (lambda f: f)
    from kokoro import KPipeline
    lang = VOICE[0]  # 'b' British English, 'a' American English
    pipe = _pipes.get(lang) or _pipes.setdefault(lang, KPipeline(lang_code=lang, repo_id="hexgrad/Kokoro-82M"))
    # One sentence per chunk, with a short breath between sentences.
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    gap = np.zeros(int(RATE * 0.16), dtype=np.float32)
    parts = []
    for _, _, audio in pipe("\n".join(sentences), voice=VOICE, speed=SPEED, split_pattern=r"\n+"):
        a = audio.numpy() if hasattr(audio, "numpy") else np.asarray(audio)
        parts += [a.astype(np.float32), gap]
    sf.write(wav, np.concatenate(parts), RATE)


def _sentence(t):
    t = str(t or "").strip()
    return t if not t or t[-1] in ".!?" else t + "."


def fallback_brief(edition):
    """When an edition has no written brief: the summary, then each story's headline and why-it-matters line,
    top stories first. Plainer than a hand-written brief, but every edition still gets audio."""
    stories = [s for s in edition.get("stories", []) if isinstance(s, dict)]
    stories.sort(key=lambda s: not s.get("top"))
    parts = [_sentence(edition.get("glance"))]
    tops = [s for s in stories if s.get("top")]
    rest = [s for s in stories if not s.get("top")]
    if tops:
        parts.append("First, the top stories.")
        parts += [_sentence(s.get("headline")) + " " + _sentence(s.get("why")) for s in tops]
    if rest:
        parts.append("In other news.")
        parts += [_sentence(s.get("headline")) + " " + _sentence(s.get("why")) for s in rest]
    return " ".join(p for p in parts if p)


def spoken_text(date, edition):
    d = datetime.date.fromisoformat(date)
    long_date = f"{d.strftime('%A')} {d.day} {d.strftime('%B')} {d.year}"
    brief = str(edition.get("brief", "")).strip() or fallback_brief(edition)
    # Most written briefs already open with the name and date; only announce them when the brief doesn't.
    intro = "" if "vertical news" in brief[:200].lower() else f"Vertical News. {long_date}. "
    text = f"{intro}{brief} That's the brief. The full stories are on the page."
    text = re.sub(r"(\d)\s*[–-]\s*(\d)", r"\1 to \2", text)   # 21–22 -> 21 to 22
    text = text.replace(" · ", ", ").replace("—", ", ").replace("–", ", ")
    return re.sub(r"\s+", " ", text).strip()


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout.strip()
    return round(float(out), 1)


def main():
    manifest = {}
    if os.path.exists(MANIFEST):
        with open(MANIFEST) as f:
            manifest = json.load(f)
    changed = False
    for path in sorted(glob.glob("editions/????-??-??.json")):
        date = os.path.basename(path)[:-5]
        with open(path) as f:
            edition = json.load(f)
        if not edition.get("stories"):
            print(f"{date}: no stories, skipped")
            continue
        text = spoken_text(date, edition)
        sha = hashlib.sha1(f"kokoro:{VOICE}:{SPEED}\n{text}".encode()).hexdigest()[:12]
        mp3 = f"editions/{date}.mp3"
        if manifest.get(date, {}).get("sha") == sha and os.path.exists(mp3):
            continue
        print(f"{date}: recording {len(text.split())} words")
        with tempfile.TemporaryDirectory() as tmp:
            wav = os.path.join(tmp, "brief.wav")
            synth(text, wav)
            # Loudness-levelled to podcast standard so every day plays at the same volume.
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                            "-ac", "1", "-ar", "24000", "-codec:a", "libmp3lame",
                            "-b:a", "64k", "-metadata", f"title=Vertical News, {date}", "-metadata", "artist=Vertical News",
                            mp3], check=True)
        manifest[date] = {"file": f"{date}.mp3", "sha": sha, "duration": duration(mp3), "voice": VOICE}
        changed = True
    if changed:
        with open(MANIFEST, "w") as f:
            json.dump(dict(sorted(manifest.items())), f, indent=2)
            f.write("\n")
    print("done" + (" (manifest updated)" if changed else " (nothing new)"))


if __name__ == "__main__":
    main()
