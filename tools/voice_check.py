"""Do the voices in a rendered clip match the voice samples?

  pip install resemblyzer
  python tools/voice_check.py scene.mp4 --ref Ria=ria.wav --ref Kabir=kabir.wav

Slices the clip's audio into 1 s windows, embeds each with a speaker-embedding model, assigns every window to the
closest reference voice and reports, per person, how many windows landed on them and how similar they are to
their own sample versus the other sample. Run it on a clip rendered WITH the voice samples and on one rendered
WITHOUT: the useful number is the difference, not the absolute score (video-model audio is noisy).
"""
import argparse, subprocess, sys, tempfile
from pathlib import Path

import numpy as np


def load(path, ff):
    from resemblyzer import preprocess_wav  # noqa: F401  (imported to fail early if missing)
    tmp = Path(tempfile.mkdtemp()) / "a.wav"
    subprocess.run([ff, "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(tmp)],
                   check=True, capture_output=True)
    import wave
    with wave.open(str(tmp)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--ref", action="append", required=True, help="Name=sample.wav (repeat per person)")
    ap.add_argument("--win", type=float, default=1.0)
    ap.add_argument("--hop", type=float, default=0.5)
    a = ap.parse_args()
    from resemblyzer import VoiceEncoder
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    enc = VoiceEncoder()
    refs = {}
    for item in a.ref:
        name, path = item.split("=", 1)
        refs[name] = enc.embed_utterance(load(path, ff))
    names = list(refs)
    sig, sr = load(a.clip, ff), 16000
    w, h = int(a.win * sr), int(a.hop * sr)
    rows = []
    for s in range(0, max(1, len(sig) - w), h):
        seg = sig[s:s + w]
        if len(seg) < w or np.sqrt(np.mean(seg ** 2)) < 0.01:  # silence
            continue
        e = enc.embed_utterance(seg)
        sims = {n: float(np.dot(e, refs[n])) for n in names}  # embeddings are L2-normalised
        rows.append((s / sr, sims))
    if not rows:
        sys.exit("No speech found in the clip's audio.")
    print(f"{len(rows)} speech windows\n")
    for n in names:
        mine = [r for r in rows if max(r[1], key=r[1].get) == n]
        if not mine:
            print(f"{n:>10}: no windows closest to this voice")
            continue
        own = np.mean([r[1][n] for r in mine])
        other = np.mean([max(v for k, v in r[1].items() if k != n) for r in mine]) if len(names) > 1 else float("nan")
        print(f"{n:>10}: {len(mine):3d} windows   sim to own sample {own:.2f}   to best other sample {other:.2f}")
    print("\nAll windows, closest voice per 0.5 s step:")
    print(" ".join(f"{t:.1f}s:{max(s, key=s.get)}" for t, s in rows))


if __name__ == "__main__":
    main()
