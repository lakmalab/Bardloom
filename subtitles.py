"""Subtitles for the finished film: an .srt per language, timed from the clips, and a soft-subtitle copy of film.mp4."""
import re
import subprocess

import h3

LANG_CODES = {"english": "eng", "spanish": "spa", "french": "fre", "german": "ger", "arabic": "ara",
              "portuguese": "por", "italian": "ita", "dutch": "dut", "russian": "rus", "japanese": "jpn",
              "korean": "kor", "chinese": "chi", "swedish": "swe", "polish": "pol", "turkish": "tur"}
PACE = 3.5  # words a second, how fast H3 speaks


def code(language):
    low = str(language or "").strip().lower()
    return LANG_CODES.get(low) or LANG_CODES.get(low.split()[0] if low else "", "und")


def stamp(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def clean(words):
    return re.sub(r"<[^>]+>|\[[^\]]*\]", "", words).strip().strip('"“”').strip()


def cues(proj, clip_lengths):
    """clip_lengths: [(start_seconds, length_seconds)] per beat, in order. Returns [(start, end, text)] with one text per
    spoken line. Lines in a clip are placed one after another at H3's speaking pace, squeezed to fit the clip."""
    out = []
    for b, (start, length) in zip(proj["beats"], clip_lengths):
        lines = [(sp, clean(w)) for sp, _, w in h3.parse_dialogue(b.get("dialogue", ""))]
        lines = [(sp, w) for sp, w in lines if w]
        if not lines:
            continue
        lead = min(0.3, length * 0.1)
        room = max(0.5, length - lead - 0.1)
        need = [max(0.8, len(w.split()) / PACE) for _, w in lines]
        scale = min(1.0, room / sum(need))
        t = start + lead
        for (sp, w), n in zip(lines, need):
            end = t + n * scale
            out.append((t, end, w))
            t = end
    return out


def to_srt(items):
    return "\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}\n" for i, (a, b, text) in enumerate(items, 1))


def mux(film, tracks, out):
    """tracks: [(srt_path, language_code)]. Copies the film and adds each as a soft subtitle track (no re-encode)."""
    args = ["-i", str(film)]
    for path, _ in tracks:
        args += ["-i", str(path)]
    args += ["-map", "0:v", "-map", "0:a?"]
    for i in range(len(tracks)):
        args += ["-map", f"{i + 1}:0"]
    args += ["-c", "copy", "-c:s", "mov_text"]
    for i, (_, lang) in enumerate(tracks):
        args += [f"-metadata:s:s:{i}", f"language={lang}"]
    args += ["-movflags", "+faststart", str(out)]
    h3._run(args)
