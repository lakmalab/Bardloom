"""MiniMax H3 reference-to-video: prompt building, workflow patching, last-frame grab and film joining."""
import staging
import json
import random
import re
import subprocess
from pathlib import Path

REF_NODE = "MiniMaxH3ReferenceToVideo"
I2V_NODE = "MiniMaxH3ImageToVideo"
GUIDE_NODE = "MiniMaxH3AddGuide"
REF_TURBO_8STEP_LORA = "minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors"
FPS = 24

INLINE_RE = re.compile(r'([^\s:"“”.…,;|/-][^:"“”]{0,40}?)\s*(?:\(([^)]*)\))?\s*[:：]\s*["“]([^"”]+)["”]')
DIALOGUE_RE = re.compile(r"^\s*([^:()]{1,60}?)\s*(?:\(([^)]*)\))?\s*[:：]\s*(.+?)\s*$")


# --------------------------------------------------------------------------- prompt
def parse_dialogue(text):
    """'Name (acting note): line' per row. Returns list of (speaker, note, line)."""
    out = []
    for row in (text or "").splitlines():
        row = row.strip().replace("**", "")
        if not row:
            continue
        inline = list(INLINE_RE.finditer(row))  # Name: "..." Name: "..." on one row
        if inline and not INLINE_RE.sub("", row).strip(" .…,;|/-—"):
            out += [(m.group(1).strip(), (m.group(2) or "").strip(), m.group(3).strip()) for m in inline]
            continue
        m = DIALOGUE_RE.match(row)
        if not m:
            raise RuntimeError(f"Dialogue line needs the form  Name (acting note): words  ->  {row}")
        out.append((m.group(1).strip(), (m.group(2) or "").strip(), m.group(3).strip()))
    return out


AGES = ("child", "teen", "young adult", "adult", "older")
MINOR_AGES = {"child", "teen"}
CHILD_WORDS = re.compile(r"\b(child|children|childhood|kids?|baby|toddler|infant|minor|teen|teens|teenager|teenage|"
                         r"schoolgirl|schoolboy|little (?:girl|boy)|young (?:girl|boy))\b|बच्च|बालक|बालिका", re.I)
ADULT_ONLY = re.compile(r"\b(nude|nudity|naked|sex|sexual|sexy|erotic|seductive|sensual|lingerie|undress\w*|"
                        r"topless|cleavage|breasts?)\b", re.I)
BODY_LORA = re.compile(r"breast|boob|bust|butt|nsfw|nude|naked|porn|body.?slider", re.I)


def norm_age(value):
    v = str(value or "").strip().lower()
    return {"kid": "child", "childhood": "child", "teenager": "teen", "young": "young adult",
            "youth": "young adult", "old": "older", "elderly": "older"}.get(v, v if v in AGES else "")


def beat_ages(beat):
    return {str(k).strip().lower(): norm_age(v) for k, v in (beat.get("ages") or {}).items() if norm_age(v)}


def same_person(a, b):
    """'Arjun' and 'Arjun Verma' are the same person."""
    a, b = (re.sub(r"\s*[\(\[].*?[\)\]]", "", x).strip().lower() for x in (a, b))  # "Charan Singh (man)" -> "charan singh"
    return bool(a and b) and (a == b or a == b.split()[0] or b == a.split()[0])


def split_members(text):
    """"Ishaan (man), Ria (woman), Kabir (man)" -> [("Ishaan", "man"), ...] (names left to right in a group photo)."""
    out = []
    for part in re.split(r"[,;\n]+", text or ""):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(.*?)\s*[\(\[](.*?)[\)\]]\s*$", part)
        out.append((m.group(1).strip(), m.group(2).strip().lower()) if m else (part, ""))
    return [x for x in out if x[0]]


def group_label(r):
    names = [n for n, _ in split_members(r.get("members"))] or [r["name"]]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def expand_ref(r):
    """A group photo becomes one person per member, all pointing at the same picture."""
    if r.get("kind") != "group":
        return [r]
    mem = split_members(r.get("members"))
    if not mem:
        return [{**r, "kind": "person"}]
    n = len(mem)
    where = {2: ["on the left", "on the right"], 3: ["on the left", "in the middle", "on the right"]}.get(n)
    out = []
    for i, (name, who) in enumerate(mem):
        pos = where[i] if where else f"number {i + 1} from the left"
        look = f"the person {pos} in the group photo" + (f", {r['look'].strip().rstrip('.')}" if r.get("look", "").strip() else "")
        out.append({**r, "kind": "person", "name": name, "who": who or r.get("who", ""), "look": look,
                    "pic_key": group_label(r)})
    return out


def clothes_beat(proj, beat):
    """When costume planning is off, don't pass written clothing to image or video prompts."""
    if proj.get("use_costumes", True) or not beat.get("wardrobe"):
        return beat
    return {**beat, "wardrobe": ""}


def pick_body(proj, beat, r):
    """File name of the full-length (outfit) photo of this person that matches the outfit chosen for the scene, or ''."""
    bodies = r.get("bodies") or []
    if not bodies:
        return ""
    outs = beat.get("outfits") or {}
    letter = next((str(v).upper() for k, v in outs.items() if same_person(k, r["name"])), "")
    if letter:
        for b in bodies:
            if str(b.get("outfit", "")).upper() == letter:
                return b["file"]
        for b in bodies:
            if not b.get("outfit"):
                return b["file"]
        return ""  # the scene wears an outfit that has no photo: the written costume is used
    return bodies[0]["file"]


AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}


def voice_of(proj, name):
    """The person photo (reference) of this name that has a voice sample, or None."""
    cands = [r for r in proj.get("refs", []) if r.get("kind") == "person" and r.get("voice") and same_person(str(name), r["name"])]
    exact = [r for r in cands if r["name"].strip().lower() == str(name).strip().lower()]
    return (exact or cands or [None])[0]


def scene_voices(proj, beat, members, exists=lambda fn: True, limit=3):
    """Voice samples for the people who speak in this scene, in speaking order: [{name, ref, file, n}].
    H3 takes at most 3 audio references. n is the <Audio n> number."""
    out, seen = [], set()
    present = [c["name"] for c in members if c.get("kind") != "place"]
    for speaker, _, _ in parse_dialogue(beat.get("dialogue", "")):
        if speaker.lower() in seen:
            continue
        seen.add(speaker.lower())
        if not any(same_person(speaker, n) for n in present):
            continue
        r = voice_of(proj, speaker)
        if r and exists(r["voice"]) and len(out) < limit:
            out.append({"name": speaker, "ref": r["id"], "file": r["voice"], "n": len(out) + 1})
    return out


def selected_refs(proj, beat):
    """The pictures ticked for this scene: people first, then places. A group photo gives one person per member.
    A person who has a full-length photo for the scene's outfit carries it as body_file."""
    by_id = {r["id"]: r for r in proj.get("refs", [])}
    chosen = []
    for i in beat.get("refs", []):
        if i not in by_id:
            continue
        for x in expand_ref(by_id[i]):
            if by_id[i].get("kind") == "person":
                body = pick_body(proj, beat, by_id[i])
                if body:
                    x = {**x, "body_file": body}
            chosen.append(x)
    return sorted(chosen, key=lambda r: r.get("kind") == "place")


def member_files(members):
    """Picture files in connection order: each person's face photo, then their full-length outfit photo."""
    files = []
    for c in members:
        for f in (c["file"], c.get("body_file")):
            if f and f not in files:
                files.append(f)
    return files


def scene_ages(proj, beat):
    return {r["name"].strip().lower(): r.get("age", "adult")
            for r in selected_refs(proj, beat) if r.get("kind") != "place"}


def age_changed(proj, a, b):
    """True when someone who is in both scenes is a different age (a time jump)."""
    def grown(ages):
        return {n: "adult" if v == "young adult" else v for n, v in ages.items()}
    x = grown(scene_ages(proj, a) or beat_ages(a))
    y = grown(scene_ages(proj, b) or beat_ages(b))
    return any(x[n] != y[n] for n in set(x) & set(y))


def has_child(beat, members, prompt=""):
    ages = set(beat_ages(beat).values()) | {c.get("age", "adult") for c in members}
    text = " ".join([prompt] + [str(beat.get(k, "")) for k in ("title", "summary", "action", "wardrobe", "legacy_prompt")]
                    + [str(x) for x in beat.get("characters", [])])
    return bool(ages & MINOR_AGES) or bool(CHILD_WORDS.search(text))


def _who(c):
    who = (c.get("who") or "person").strip()
    age = c.get("age", "adult")
    if not c.get("who"):
        return {"child": "young child", "teen": "teenager", "young adult": "young adult",
                "older": "older person"}.get(age, "person")
    young = {"woman": "girl", "female": "girl", "wife": "girl", "man": "boy", "male": "boy", "husband": "boy"}
    if age == "child":
        return f"{young.get(who.lower(), who)} (a young child)"
    if age == "teen":
        return f"teenage {young.get(who.lower(), who)}"
    if age in ("young adult", "older"):
        return f"{'young' if age == 'young adult' else 'older'} {who}"
    return who


def clip_seconds(proj, beat):
    """Length of this scene's clip: its own setting, otherwise the film's default."""
    try:
        v = int(float(beat.get("seconds")))
        if 2 <= v <= 30:
            return v
    except (TypeError, ValueError):
        pass
    return int(proj.get("clip_seconds") or 8)


SPEECH_LEAD_IN = 0.7   # seconds of silence before the first line
SPEECH_GAP = 0.4       # pause between two lines


def speech_seconds(words, language):
    """Rough spoken length of one line, plus a short stop at each sentence end."""
    n = len(re.findall(r"\S+", words))
    rate = 2.6
    return max(0.8, n / rate + 0.3 * len(re.findall(r"[.?!।…]", words)))


def timed_action(action, seconds):
    """Put the action in playback order with times (0-3s, 3-6s...). Short clips and one-sentence actions stay as written."""
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", action.strip()) if x.strip()]
    if seconds < 6 or len(sentences) < 2:
        return action.rstrip(".") + ". "
    groups = min(3, len(sentences))
    per, extra = divmod(len(sentences), groups)
    out, start, k = [], 0.0, 0
    for g in range(groups):
        n = per + (1 if g < extra else 0)
        end = round(seconds * (g + 1) / groups, 1)
        out.append(f"({start:g}-{end:g}s) " + " ".join(sentences[k:k + n]))
        start, k = end, k + n
    return " ".join(x.rstrip() if x.endswith((".", "!", "?")) else x.rstrip() + "." for x in out) + " "


_STOP_MOTION_RE = re.compile(r"\b(stop[- ]motion|claymation|clay animation|puppet animation|felt animation|paper cutout)\b", re.I)
_2D_ANIM_RE = re.compile(r"\b(2d|hand[- ]drawn|hand[- ]painted|ink[- ]wash|shuimo|sumi[- ]e|watercolor|watercolour|"
                         r"cel animation|traditional animation|frame[- ]by[- ]frame|illustrated|illustration|anime|"
                         r"cartoon|woodblock|gouache|pencil|charcoal|pastel|storybook|xuan|rice paper|brush ?work|"
                         r"calligraphy|comic|manga)\b", re.I)
_ANY_ANIM_RE = re.compile(r"\b(animation|animated|cgi|3d render|pixar|stylized)\b", re.I)


def _style_source(proj):
    """Style text used to infer whether the film is live-action or animated."""
    return " ".join(str(proj.get(k) or "") for k in ("style_bible", "style_pref")).strip()


def is_animation(proj):
    src = _style_source(proj)
    return bool(_STOP_MOTION_RE.search(src) or _2D_ANIM_RE.search(src) or _ANY_ANIM_RE.search(src))


def infer_medium(proj):
    """Return a medium + natural motion instruction matching the film's actual visual style."""
    src = _style_source(proj)
    if _STOP_MOTION_RE.search(src):
        return ("The target video is tactile stop-motion animation with authentic handmade texture, physical weight, "
                "and expressive character timing.")
    if _2D_ANIM_RE.search(src):
        return ("The target video is handcrafted 2D animation with organic timing, expressive poses, natural weight, "
                "subtle hand-drawn line variation, and fluid secondary motion in hair, fabric, and atmosphere.")
    if _ANY_ANIM_RE.search(src):
        return ("The target video is stylized animation with fluid, expressive character movement, natural weight, "
                "anticipation, and believable follow-through.")
    return ("The target video is live-action with natural, unforced human performance, subtle breathing, "
            "believable weight, and organic motion.")


def _lang_label(lang):
    l = str(lang or "English").strip()
    return l[:1].upper() + l[1:] if l and l.islower() else (l or "English")


def avoid_line(proj, beat):
    """What this clip must not do: standing rules for the scene, plus the film's own list."""
    items = []
    if beat.get("characters"):
        items.append("extra people who are not part of this scene")
    if beat.get("wardrobe") or beat.get("outfits"):
        items.append("any change of clothing")
    if beat.get("blocking"):
        items.append("mirrored or swapped positions")
    if is_animation(proj):
        items += ["stiff mannequin-like poses", "frozen expressions", "plastic AI gloss",
                  "morphing limbs or faces", "sudden undescribed cuts", "on-screen text, subtitles or logos"]
    else:
        items += ["stiff robotic motion", "frozen expressions", "sudden undescribed cuts",
                  "on-screen text, subtitles or logos"]
    extra = [x.strip() for x in re.split(r"[,\n;]", proj.get("avoid") or "") if x.strip()]
    return "Avoid: " + ", ".join(items + extra) + "."



_Q = (r"""(?:"[^"\n]{3,}"|“[^”\n]{3,}”|(?<![\w])'(?:[^'\n]|(?<=\w)'(?=\w)){3,}'(?![\w])"""
      r"""|‘(?:[^’\n]|(?<=\w)’(?=\w)){3,}’)""")
_V = (r"(?:says?|said|saying|replies|replied|asks?|asked|tells?|told|whispers?|whispered|shouts?|shouted|adds?|added|"
      r"answers?|answered|continues?|continued|declares?|declared|insists?|insisted|murmurs?|murmured|mutters?|muttered)")
_SPEECH_AFTER_VERB = re.compile(rf"\b{_V}\b(?:\s+(?:to|at)\s+[\w ]{{1,20}}?)?\s*[:,]?\s*{_Q}", re.I)
_SPEECH_BEFORE_VERB = re.compile(rf"{_Q}[,.!?]?\s*((?:\w+\s+)?){_V}\b", re.I)


def without_speech(text):
    """The spoken words belong in the dialogue lines only. A line quoted after 'says' in the scene description would be
    spoken as well, in whatever language it was written in, so the description keeps the act of speaking, not the words.
    Quotes that are not speech (a sign that reads "Closed") are left alone."""
    if not text:
        return text
    def after(m):
        nxt = m.string[m.end():].lstrip()[:1]
        return "speaks the line given in the dialogue" + ("." if not nxt or nxt.isupper() else "")
    out = _SPEECH_AFTER_VERB.sub(after, text)

    def before(m):
        lead = m.string[:m.start()].rstrip()
        who = m.group(1) or ""
        word = f"{who}speaks"
        return word[0].upper() + word[1:] if not lead or lead[-1] in ".!?" else word
    out = _SPEECH_BEFORE_VERB.sub(before, out)
    return re.sub(r"\s{2,}", " ", out).strip()


# --------------------------------------------------------------------------- prompt hygiene
GARMENT = re.compile(r"\b(saree|sari|kurta|kurti|dupatta|lehenga|salwar|shirt|t-shirt|tee|jeans|dress(?:ed)?|gown|jacket|coat|"
                     r"suit|blazer|sherwani|shawl|scarf|turban|hijab|uniform|blouse|skirt|trousers|pants|sweater|hoodie|veil|"
                     r"bindi|jewell?ery|wearing|wears|clothes|clothing|costume|outfit|attire|garments?)\b", re.I)
CUT_SENTENCE = re.compile(r"^\s*(?:(?:smash|hard|jump|quick|match)[- ])?cut(?:s|ting)?\s+(?:to|back to)\b", re.I)
CUT_CLAUSE = re.compile(r"[,;]?\s*(?:and\s+)?(?:then\s+)?(?:(?:smash|hard|jump|quick|match)[- ])?cut(?:s|ting)?\s+(?:to|back to)\b[^.!?\n]*",
                        re.I)
NOW_ASIDE = re.compile(r",\s*now\s+(?:wearing|dressed in)\b[^,.;!?\n]*,", re.I)
NOW_WEARING = re.compile(r"\bnow\s+(?:wearing|dressed in)\b", re.I)


def cast_names(proj):
    """Every name a style text must not contain: full names and first names of the cast and of the scenes' characters."""
    names = set()
    for r in proj.get("refs", []):
        for n in [r.get("name", "")] + [m[0] for m in split_members(r.get("members"))]:
            n = re.sub(r"\s*[\(\[].*?[\)\]]", "", str(n)).strip()
            if n:
                names.add(n)
                names.add(n.split()[0])
    for b in proj.get("beats", []):
        for n in b.get("characters", []):
            n = re.sub(r"\s*[\(\[].*?[\)\]]", "", str(n)).strip()
            if n:
                names.add(n.split()[0])
    return {n for n in names if len(n) >= 3}


def clean_style(text, names=()):
    """The film's look is for every clip, so it may not name a character or say what anyone wears: a sentence that does
    (\"...the red of Maya's clothing\") would put that person and that garment into every scene. Such sentences are dropped."""
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    pat = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?!\w)", re.I) \
        if names else None
    keep = []
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if GARMENT.search(sent) or (pat and pat.search(sent)):
            continue
        keep.append(sent)
    return " ".join(keep).strip()


def proj_style(proj):
    return clean_style(proj.get("style_bible") or "", cast_names(proj))


def single_clip(text):
    """One clip is one continuous shot: 'Cut to ...' sentences and clauses, and sentences that announce a change of
    clothes ('now wearing ...'), are taken out."""
    if not text:
        return text
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", str(text).strip()):
        if CUT_SENTENCE.match(sent):
            continue
        sent = CUT_CLAUSE.sub("", sent)
        sent = NOW_ASIDE.sub("", sent)
        if NOW_WEARING.search(sent):
            continue
        sent = re.sub(r"\s{2,}", " ", sent).strip(" ,;")
        if sent and sent.strip(".!?"):
            out.append(sent if re.search(r"[.!?]$", sent) else sent + ".")
    return " ".join(out)


# --------------------------------------------------------------------------- quality helpers
FIXES = {  # "What went wrong?": key -> (label, sentence added to this scene's prompt, starts fresh from the references, drops voice samples)
    "face": ("Face drifted", "Keep every face exactly as in the reference photos: the same facial structure, skin tone and hair in every frame.", True, False),
    "outfit": ("Wrong outfit", "Each person wears exactly the clothes described and shown in the reference pictures in every frame: nothing is added, removed or changed.", True, False),
    "positions": ("Positions flipped", "Keep the positions fixed: who stands or sits on which side stays the same in every frame; nobody swaps places and nothing is mirrored.", False, False),
    "speech": ("Extra speech", "Only the lines given above are spoken, each once, by the person named. No other words, no murmuring, no repeated lines, no speech in any other language; every other mouth stays closed.", True, True),
}


def fix_keys(beat):
    return [k for k in (beat.get("fixes") or []) if k in FIXES]


def short_clip(planned, real):
    """True when a clip came out clearly shorter than planned (a few frames of rounding do not count)."""
    try:
        planned, real = float(planned), float(real)
    except (TypeError, ValueError):
        return False
    return planned > 0 and real < planned * 0.92 - 0.2


IMAGE_PROMPT_HINT = re.compile(r'high_level_description|compositional_deconstruction|"?style_description"?\s*:|\bbbox\b', re.I)


def looks_like_image_prompt(text):
    """A scene description that is really an image-model prompt (JSON from the Ideogram writer, or its field names)."""
    t = str(text or "").strip()
    return bool(t) and bool(IMAGE_PROMPT_HINT.search(t) or (t.startswith("{") and t.rstrip().endswith("}")))


def chain_depth(proj, i, continues, limit=0):
    """How many clips in a row, directly before scene i, carried straight on from the one before them.
    Walks forward so that a clip the limit forced to start fresh restarts the count."""
    n = 0
    for j in range(1, i):
        if continues(proj, j):
            n = 0 if limit and n >= limit else n + 1
        else:
            n = 0
    return n


def compose_i2v_prompt(proj, beat, members=(), timeline=True, has_last_frame=False):
    """Prompt for ComfyUI's MiniMax H3 first-frame image-to-video workflow."""
    beat = clothes_beat(proj, beat)
    names = list(dict.fromkeys(str(x) for x in (beat.get("characters") or [])))
    tags = {name: f"<Subject {i + 1}>" for i, name in enumerate(names)}
    lower = {name.lower(): tag for name, tag in tags.items()}
    pattern = "|".join(re.escape(n) for n in sorted(tags, key=len, reverse=True))
    def _tag_text(text):
        if not pattern:
            return str(text or "")
        out = re.sub(rf"(?<!\w)(?:{pattern})(?!\w)",
                     lambda m: lower[m.group(0).lower()], str(text or ""), flags=re.I)
        return re.sub(r"\b(?:the|THE|The)\s+(<Subject \d+>)", r"\1", out)

    tagged = _tag_text
    definitions = ["<Picture 1> is the exact first frame of this video."]
    if has_last_frame:
        definitions.append("<Picture 2> is the exact final frame of this video.")
    definitions.extend(f"{tag} is {name} as shown in <Picture 1>; keep their identity and appearance consistent."
                       for name, tag in tags.items())
    if beat.get("location"):
        definitions.append(f"The setting is {beat['location']}, as shown in <Picture 1>.")

    action = tagged(beat.get("action") or beat.get("summary") or beat.get("title") or "A single scene")
    has_cam_text = bool(str(beat.get("camera") or "").strip())
    stage = (staging.short_text(proj, beat, include_camera=not has_cam_text)
             if (beat.get("blocking") or beat.get("shot_size") or beat.get("move")) else "")
    style = (proj_style(proj) or clean_style(proj.get("style_pref") or "", cast_names(proj))
             or "Grounded natural realism").rstrip(".")
    details = [infer_medium(proj), style + "."]
    if beat.get("shot") and not stage:
        details.append(beat["shot"].rstrip(".") + ".")
    if stage:
        details.append(tagged(stage).rstrip(".") + ".")
    if beat.get("wardrobe"):
        details.append(tagged(beat["wardrobe"]).rstrip(".") + ".")
    else:
        details.append("Each person wears their own clothes as shown in the reference image or first frame; nobody wears another person's clothes.")
    details.append(timed_action(action, clip_seconds(proj, beat)).strip() if timeline else action.strip())
    if has_cam_text:
        details.append(tagged(single_clip(beat["camera"])).rstrip(".") + ".")
    details.append(avoid_line(proj, beat))

    lang = _lang_label(proj.get("language"))
    lines = parse_dialogue(beat.get("dialogue", ""))
    dialogue = []
    for speaker, note, words in lines:
        sp_clean = re.sub(r"^the\s+", "", speaker.strip(), flags=re.I)
        who = lower.get(speaker.lower()) or lower.get(sp_clean.lower()) or speaker
        manner = f" ({tagged(note)})" if note else ""
        dialogue.append(f'{who}{manner} says, <d>[{lang}] {words.strip()}</d>')
    if fix_keys(beat):
        details.append("Important: " + " ".join(FIXES[k][1] for k in fix_keys(beat)))
    if has_last_frame:
        details.append("End on the exact composition shown in <Picture 2>.")
    return "\n".join([
        "subject_definitions:", *definitions, "", "summary:",
        "[first-frame image-to-video] " + tagged(beat.get("summary") or beat.get("title") or "A single scene").strip(), "",
        "detailed_description:", "[Shot 1] " + " ".join(details), "",
        "dialogue:", *(dialogue or ["No dialogue in this clip: every mouth stays closed, with no lip movement and no voices."]), "",
        "overall_soundscape: " + (beat.get("sound") or "Quiet natural ambience matching the location."), "",
        "non_diegetic_music: N/A",
    ])


def compose_prompt(proj, beat, members, continued, frame_picture, voices=None, timeline=True, match_picture=None,
                   end_picture=None):
    """Build the six-section MiniMax H3 full-reference prompt.

    members: the ticked references in the order their pictures are connected (<Picture 1>, <Picture 2>...).
    """
    beat = clothes_beat(proj, beat)
    files = member_files(members)
    people = [c for c in members if c.get("kind") != "place"]
    firsts = [c["name"].split()[0].lower() for c in people if c["name"].split()]
    tags = {}
    for i, c in enumerate(members):
        name = c["name"].strip()
        tags[name] = f"<Subject {i + 1}>"
        first = name.split()[0]
        if c.get("kind") != "place" and firsts.count(first.lower()) == 1:
            tags.setdefault(first, f"<Subject {i + 1}>")

    def tagged(text):
        if not tags:
            return text
        pattern = "|".join(re.escape(n) for n in sorted(tags, key=len, reverse=True))
        lower = {n.lower(): t for n, t in tags.items()}
        out = re.sub(rf"(?<!\w)(?:{pattern})(?!\w)", lambda m: lower[m.group(0).lower()], text, flags=re.I)
        return re.sub(r"\b(?:the|THE|The)\s+(<Subject \d+>)", r"\1", out)

    defs, keep = [], []
    for i, c in enumerate(members):
        pic = files.index(c["file"]) + 1
        look = f", {c['look'].strip().rstrip('.')}" if c.get("look", "").strip() else ""
        if c.get("kind") == "place":
            defs.append(f"<Subject {i + 1}> is the {c['name']} environment in <Picture {pic}>{look}.")
            keep.append(f"<Subject {i + 1}> (appears in [Shot 1]): partially_preserved - the architecture, furnishings, "
                        f"materials and colours from <Picture {pic}> are retained; the camera angle may differ.")
        else:
            body = files.index(c["body_file"]) + 1 if c.get("body_file") else 0
            defs.append(f"<Subject {i + 1}> is {c['name']}, the {_who(c)} in <Picture {pic}>{look}."
                        + (f" The full outfit of <Subject {i + 1}> is shown in <Picture {body}>." if body else ""))
            keep.append(f"<Subject {i + 1}> (appears in [Shot 1]): fully_preserved - the face, facial structure, "
                        f"skin tone and hair from <Picture {pic}> are retained exactly"
                        + (f", and the complete outfit from <Picture {body}> (every garment, accessory, colour and shade, "
                           f"including any scarf or jacket) is worn exactly as shown." if body else "."))
            if not body and not beat.get("wardrobe"):
                source = frame_picture if continued and frame_picture else pic
                keep[-1] += (f" <Subject {i + 1}> wears their own clothes as seen on them in <Picture {source}>"
                             + (", never the clothes of another subject." if len(people) > 1 else "."))
    if continued and frame_picture:
        defs.append(f"<Picture {frame_picture}> is the first frame of [Shot 1], the final frame of the previous clip.")
        keep.append(f"<Picture {frame_picture}> ([Shot 1] first frame): fully_preserved - composition, positions, "
                    f"clothing, background and lighting carry on without a jump.")
    if match_picture:  # a guide only: the clip starts fresh and sharp from the references
        defs.append(f"<Picture {match_picture}> shows the last moment of the previous clip. It is only a guide for the place, "
                    f"who stands where, what they wear and the light. Do not copy its framing, softness or compression.")
        keep.append(f"<Picture {match_picture}> (guide): partially_preserved - the place, the positions of the people, their clothing "
                    f"and the light are retained; the camera angle and the sharpness come from the other pictures.")

    if end_picture:  # the next scene's approved still: this clip is meant to end on it
        defs.append(f"<Picture {end_picture}> is the final frame of [Shot 1]: the picture the next scene opens on.")
        keep.append(f"<Picture {end_picture}> ([Shot 1] last frame): fully_preserved - the composition, positions, clothing, "
                    f"background and lighting of the last moment match it.")

    vdefs, vkeep = [], []
    is_legacy = not beat.get("action") and (beat.get("legacy_prompt") or "").strip()
    if voices and not is_legacy:  # each speaker's voice sample goes in as <Audio n>: it gives the voice, the line stays in the text
        sid_of = {}
        for sp, _, _ in parse_dialogue(beat.get("dialogue", "")):
            sid_of.setdefault(sp.lower(), f"S{len(sid_of) + 1}")
        for v in voices:
            who = next((t for n, t in tags.items() if n.lower() == v["name"].lower()), None) or \
                next((f"<Subject {i + 1}>" for i, c in enumerate(members)
                      if c.get("kind") != "place" and same_person(v["name"], c["name"])), v["name"])
            sid = sid_of.get(v["name"].lower(), "S1")
            vdefs.append(f"<Audio {v['n']}> is the voice-timbre reference for {who} ({sid}): {who} speaks their line in that voice.")
            vkeep.append(f"<Audio {v['n']}>: reference - the voice timbre of {who} only; the words come from the line in "
                         f"this prompt, said once. Nothing that is said in the sample itself is repeated.")
    present = " and ".join(f"<Subject {i + 1}>" for i, c in enumerate(members) if c.get("kind") != "place")
    task = "keyframe completion + reference generation" if continued and frame_picture else "reference generation"
    if vdefs:
        task += " + audio reference"
    has_speech = bool(parse_dialogue(beat.get("dialogue", "")))
    clean = (lambda t: single_clip(without_speech(t))) if has_speech else single_clip
    plain = lambda t: "" if looks_like_image_prompt(t) else t  # an image prompt must never leak into the video prompt
    head = ["subject_definitions:", *defs, *vdefs, "",
            "summary:",
            f"[{task}] {tagged(clean(plain(beat.get('summary')) or beat.get('title') or 'A single scene')).rstrip('.')}. "
            f"The scene features {present or 'the described setting'}.", "",
            "retention_analysis:", *keep, *vkeep, ""]

    legacy = "" if beat.get("action") else (beat.get("legacy_prompt") or "").strip()
    if legacy:  # scene written by an earlier version of the app: keep its text, add the picture references
        legacy = re.sub(r"^integrated_multimodal_description\s*:\s*", "", legacy)
        spoken = re.split(r"(\n\s*overall_soundscape\s*:)", legacy, maxsplit=1)
        body = tagged(spoken[0]) + "".join(spoken[1:])
        out = head + ["detailed_description:", body]
        if "overall_soundscape" not in legacy:
            out += ["", "overall_soundscape: " + (beat.get("sound") or "Quiet natural ambience matching the location."),
                    "", "non_diegetic_music: N/A"]
        return "\n".join(out)

    lines = parse_dialogue(beat.get("dialogue", ""))
    speakers = {}
    spoken = []
    lang = _lang_label(proj.get("language"))
    seconds = clip_seconds(proj, beat)
    cleaned = []
    for speaker, note, words in lines:
        words = words.strip().strip('"“”')
        if not re.search(r"[.?!।…]$", words):
            words += "।" if lang.lower().startswith("hi") else "."
        cleaned.append((speaker, note, words, speech_seconds(words, lang)))
    total = sum(c[3] for c in cleaned) + SPEECH_GAP * max(0, len(cleaned) - 1)
    cursor = max(0.0, min(SPEECH_LEAD_IN, seconds - total - 0.3))
    first_start = cursor
    for speaker, note, words, dur in cleaned:
        sp_clean = re.sub(r"^the\s+", "", speaker.strip(), flags=re.I)
        sid = speakers.setdefault(sp_clean.lower(), f"S{len(speakers) + 1}")
        tag = next((t for n, t in tags.items() if n.lower() in (speaker.lower(), sp_clean.lower())), None) or \
            next((f"<Subject {i + 1}>" for i, c in enumerate(members)
                  if c.get("kind") != "place" and same_person(sp_clean, c["name"])), None)
        who = f"{tag} ({sid})" if tag else f"{speaker} ({sid})"
        manner = f", {tagged(note).rstrip('.')}," if note else ""
        end = min(float(seconds), cursor + dur)
        spoken.append(f"({cursor:.1f}-{end:.1f}s) {who}{manner} says, <d>[{lang}] {words}</d>")
        cursor = end + SPEECH_GAP
    last_end = max(first_start, cursor - SPEECH_GAP)

    action = tagged(clean(plain(beat.get("action")) or plain(beat.get("summary")) or beat.get("title") or "")).strip()
    if not action:
        raise RuntimeError("This scene has no action description yet. Write the script first.")
    opening = f"The shot begins from <Picture {frame_picture}>. " if continued and frame_picture else ""
    has_cam_text = bool(str(beat.get("camera") or "").strip())
    stage = (staging.short_text(proj, beat, include_camera=not has_cam_text)
             if (beat.get("blocking") or beat.get("shot_size") or beat.get("move")) else "")
    if stage:
        parts = [opening, tagged(stage).rstrip() + " "]
    else:
        parts = [opening, f"{beat.get('shot', '').rstrip('.')}. " if beat.get("shot") else ""]
    if beat.get("location"):
        parts.append(f"Setting: {beat['location'].rstrip('.')}. ")
    if beat.get("wardrobe"):
        wardrobe_text = re.sub(r"\bnow\s+(?=wearing|dressed)", "", beat["wardrobe"], flags=re.I)
        parts.append(f"{tagged(wardrobe_text).rstrip('.')}. ")
    parts.append((timed_action(action, clip_seconds(proj, beat)) if timeline else action.rstrip(".") + ". "))
    if has_cam_text:
        parts.append(f"{tagged(single_clip(beat['camera'])).rstrip('.')}. ")
    if spoken:
        lang_rule = (f"Everyone speaks only English, with natural pacing and tone."
                     if lang.lower().startswith("en")
                     else f"Everyone speaks only {lang} (no English or any other language).")
        parts.append(" ".join(spoken) + f" {lang_rule} Each dialogue line is spoken once at its cue; "
                     f"between and after the lines, characters stay silent with natural breathing, blinks, "
                     f"and subtle listening reactions.")
    else:
        parts.append("Nobody speaks in this clip: every mouth stays closed, with no lip movement and no voices; only room sound and natural ambience.")
    if end_picture:
        parts.append(f" The shot ends on <Picture {end_picture}>.")
    parts.append(" " + avoid_line(proj, beat))
    fixes = [FIXES[k][1] for k in fix_keys(beat)]
    if fixes:
        parts.append(" Important: " + " ".join(fixes))

    style = (proj_style(proj) or clean_style(proj.get("style_pref") or "", cast_names(proj)) or "Grounded natural realism").strip().rstrip(".")
    return "\n".join(head + [
        "detailed_description:",
        f"{infer_medium(proj)} {style}.",
        "[Shot 1] " + "".join(parts).strip(), "",
        "overall_soundscape: " + (beat.get("sound") or "Quiet natural ambience matching the location.")
        + (" No voices or speech in the ambience apart from the dialogue lines." if spoken else ""), "",
        "non_diegetic_music: N/A",
    ])


# --------------------------------------------------------------------------- workflow
def frame_count(seconds):
    n = max(5, round(float(seconds) * FPS))
    while n % 17 != 5:
        n += 1
    return n


def find_nodes(wf, class_type):
    return [nid for nid, n in wf.items() if n.get("class_type") == class_type]


def links_of(node):
    return [v[0] for v in node.get("inputs", {}).values()
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int)]


def check_workflow(wf):
    if len(find_nodes(wf, REF_NODE)) + len(find_nodes(wf, I2V_NODE)) != 1:
        raise RuntimeError("The MiniMax workflow needs exactly one H3 Image to Video or Reference to Video node.")
    if not find_nodes(wf, "SaveVideo") and not find_nodes(wf, "VHS_VideoCombine"):
        raise RuntimeError("The MiniMax workflow needs a Save Video node.")
    node_type = I2V_NODE if find_nodes(wf, I2V_NODE) else REF_NODE
    ref = wf[find_nodes(wf, node_type)[0]]
    if not isinstance(ref["inputs"].get("vae"), list):
        raise RuntimeError(f"Connect the video VAE to the {node_type} node.")


def is_i2v(wf):
    return bool(find_nodes(wf, I2V_NODE))


def loras(wf):
    out = []
    for nid, n in wf.items():
        if "lora" in n.get("class_type", "").lower() and "lora_name" in n.get("inputs", {}):
            out.append({"node": nid, "name": n["inputs"]["lora_name"],
                        "strength": n["inputs"].get("strength_model", n["inputs"].get("strength_model_1"))})
    return out


def _free_id(wf, start):
    while str(start) in wf:
        start += 1
    return str(start)


def _rewire(wf, old, new, skip=()):
    for nid, n in wf.items():
        if nid in skip:
            continue
        for k, v in n.get("inputs", {}).items():
            if isinstance(v, list) and v == old:
                n["inputs"][k] = list(new)


def _prune(wf):
    """Keep only what feeds the saved video (plus clean-up nodes hanging off it).

    This drops the built-in prompt upsampler, preview boxes and unused image loaders.
    """
    savers = [nid for nid, n in wf.items() if n.get("class_type") in ("SaveVideo", "VHS_VideoCombine")]
    roots = list(savers)
    roots += [nid for nid, n in wf.items()
              if n.get("class_type") in ("VRAMCleanup", "RAMCleanup") and set(links_of(n)) & set(savers)]
    keep, todo = set(), roots
    while todo:
        nid = todo.pop()
        if nid in keep or nid not in wf:
            continue
        keep.add(nid)
        todo += links_of(wf[nid])
    return {nid: n for nid, n in wf.items() if nid in keep}


def build(wf, prompt, ref_images, seconds, first_frame=None, skip_loras=(), prefix=None,
          width=None, height=None, seed=None, child_scene=False, ref_audios=(), last_frame=None, steps=None):
    """Return a patched copy of the workflow.

    ref_images: ComfyUI file names, in <Picture N> order.
    first_frame: ComfyUI file name to pin at frame 0 of the new clip.
    """
    wf = json.loads(json.dumps(wf))
    check_workflow(wf)
    i2v = is_i2v(wf)
    steps = int(steps) if steps is not None else None
    if steps is not None:
        patched_steps = False
        for n in wf.values():
            inputs = n.get("inputs", {})
            if n.get("class_type") == "BasicScheduler" and "steps" in inputs:
                inputs["steps"] = steps
                patched_steps = True
            elif (n.get("class_type") == "PrimitiveInt" and
                  "step" in str(n.get("_meta", {}).get("title", "")).lower() and "value" in inputs):
                inputs["value"] = steps
                patched_steps = True
        if not patched_steps:
            raise RuntimeError("This MiniMax workflow has no supported denoising-step control.")
    ref_id = find_nodes(wf, I2V_NODE if i2v else REF_NODE)[0]
    ref = wf[ref_id]["inputs"]
    if not i2v and len(ref_images) > 9:
        raise RuntimeError("MiniMax H3 accepts at most 9 reference images.")

    if child_scene and ADULT_ONLY.search(prompt):
        raise RuntimeError("This scene includes a child, so adult or body-focused wording is not allowed in it.")
    if not i2v and steps == 8:
        base_nodes = find_nodes(wf, "UNETLoader")
        shifts = find_nodes(wf, "MiniMaxH3SigmaShift")
        samplers = find_nodes(wf, "SamplerCustomAdvanced")
        guiders = find_nodes(wf, "BasicGuider")
        if not base_nodes or not shifts or not samplers or not guiders:
            raise RuntimeError("The earlier workflow needs its native H3 sampler nodes for 8-step Turbo.")
        lora_id = _free_id(wf, 9401)
        wf[lora_id] = {"class_type": "LoraLoaderModelOnly",
                       "inputs": {"model": [base_nodes[0], 0], "lora_name": REF_TURBO_8STEP_LORA,
                                  "strength_model": 1.0},
                       "_meta": {"title": "MiniMax H3 Ref2V Turbo 8-step LoRA"}}
        for nid in shifts:
            wf[nid]["inputs"]["model"] = [lora_id, 0]
        for nid in guiders:
            wf[nid]["inputs"]["model"] = [shifts[0], 0]
        scheduler_id = _free_id(wf, 9501)
        wf[scheduler_id] = {"class_type": "BasicScheduler",
                            "inputs": {"scheduler": "simple", "steps": 8, "denoise": 1.0,
                                       "model": [base_nodes[0], 0]},
                            "_meta": {"title": "Ref2V Turbo 8-step schedule"}}
        for nid in samplers:
            wf[nid]["inputs"]["sigmas"] = [scheduler_id, 0]
    drop = set(skip_loras)
    def _is_turbo(node):
        return "turbo_8step" in str(node.get("inputs", {}).get("lora_name", "")).lower()

    for nid, n in wf.items():
        if "lora" in n.get("class_type", "").lower():
            if _is_turbo(n):
                if steps is not None and steps != 8:
                    drop.add(nid)  # The eight-step Turbo LoRA must be removed for the standard schedule.
                else:
                    drop.discard(nid)  # Turbo and its eight-step sampler are a matched pair.
            elif child_scene or BODY_LORA.search(json.dumps(n.get("inputs", {}))):
                drop.add(nid)
    for nid in drop:
        node = wf.get(nid)
        if not node:
            continue
        if isinstance(node["inputs"].get("model"), list):
            _rewire(wf, [nid, 0], node["inputs"]["model"], skip=(nid,))
        if isinstance(node["inputs"].get("clip"), list):
            _rewire(wf, [nid, 1], node["inputs"]["clip"], skip=(nid,))

    if i2v:
        start = first_frame or (ref_images[0] if ref_images else None)
        for key in ("first_frame", "last_frame"):
            ref.pop(key, None)
        if start:
            nid = _free_id(wf, 9001)
            wf[nid] = {"class_type": "LoadImage", "inputs": {"image": start}, "_meta": {"title": "First frame"}}
            ref["first_frame"] = [nid, 0]
        if last_frame:
            nid = _free_id(wf, 9002)
            wf[nid] = {"class_type": "LoadImage", "inputs": {"image": last_frame}, "_meta": {"title": "Last frame"}}
            ref["last_frame"] = [nid, 0]
    else:
        for k in [k for k in ref if k.startswith(("ref_images.", "ref_videos.", "ref_video_audios.", "ref_audios."))]:
            del ref[k]
        for i, name in enumerate(ref_images):
            nid = _free_id(wf, 9001 + i)
            wf[nid] = {"class_type": "LoadImage", "inputs": {"image": name}, "_meta": {"title": f"Reference {i + 1}"}}
            ref[f"ref_images.ref_image_{i}"] = [nid, 0]

    for i, name in enumerate(ref_audios[:3] if not i2v else ()):
        nid = _free_id(wf, 9301 + i)
        wf[nid] = {"class_type": "LoadAudio", "inputs": {"audio": name}, "_meta": {"title": f"Voice sample {i + 1}"}}
        ref[f"ref_audios.ref_audio_{i}"] = [nid, 0]
    if ref_audios and "audio_vae" not in ref:  # without the audio VAE a voice sample only reaches the text encoder
        dec = find_nodes(wf, "VAEDecodeAudio")
        if dec and isinstance(wf[dec[0]]["inputs"].get("vae"), list):
            ref["audio_vae"] = list(wf[dec[0]]["inputs"]["vae"])

    ref["prompt"] = prompt
    ref["length"] = frame_count(seconds)
    if width:
        ref["width"] = int(width)
    if height:
        ref["height"] = int(height)

    # remove guides saved inside the workflow: the app decides what gets pinned
    for gid in find_nodes(wf, GUIDE_NODE) if not i2v else []:
        _rewire(wf, [gid, 0], wf[gid]["inputs"]["positive"], skip=(gid,))
        del wf[gid]

    if first_frame and not i2v:
        load_id = _free_id(wf, 9101)
        wf[load_id] = {"class_type": "LoadImage", "inputs": {"image": first_frame},
                       "_meta": {"title": "Last frame of previous clip"}}
        guide_id = _free_id(wf, 9201)
        _rewire(wf, [ref_id, 0], [guide_id, 0])
        wf[guide_id] = {"class_type": GUIDE_NODE,
                        "inputs": {"positive": [ref_id, 0], "latent": [ref_id, 1], "vae": list(ref["vae"]),
                                   "image": [load_id, 0], "frame_idx": 0},
                        "_meta": {"title": "Pin first frame"}}

    if last_frame and not i2v:  # pin the end of the clip to a known picture (the next scene's approved still)
        load2 = _free_id(wf, 9102)
        wf[load2] = {"class_type": "LoadImage", "inputs": {"image": last_frame}, "_meta": {"title": "Next scene's still"}}
        prev_id = next((g for g in find_nodes(wf, GUIDE_NODE)), ref_id)
        guide2 = _free_id(wf, 9202)
        _rewire(wf, [prev_id, 0], [guide2, 0])
        wf[guide2] = {"class_type": GUIDE_NODE,
                      "inputs": {"positive": [prev_id, 0], "latent": [ref_id, 1], "vae": list(ref["vae"]),
                                 "image": [load2, 0], "frame_idx": -1},
                      "_meta": {"title": "Pin last frame"}}

    seed = random.randint(0, 2 ** 53) if seed is None else seed
    for n in wf.values():
        inp = n.get("inputs", {})
        for k in ("seed", "noise_seed"):
            if isinstance(inp.get(k), (int, float)) and not isinstance(inp.get(k), bool):
                inp[k] = seed
        if prefix and n.get("class_type") in ("SaveVideo", "VHS_VideoCombine"):
            inp["filename_prefix"] = prefix
    graph = _prune(wf)
    if any(nid in graph and "lora" in graph[nid]["class_type"].lower() for nid in drop) or (
            child_scene and any("lora" in n["class_type"].lower() and not _is_turbo(n) for n in graph.values())):
        raise RuntimeError("A LoRA in this workflow can't be switched off automatically. Remove it in ComfyUI, "
                           "export the workflow again and upload it.")
    return graph


# --------------------------------------------------------------------------- ffmpeg
def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        import shutil
        exe = shutil.which("ffmpeg")
        if exe:
            return exe
    raise RuntimeError("ffmpeg is missing. Close the app and run start.bat again to install it.")


def _run(args):
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-y", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + r.stderr.strip()[-600:])
    return r


def audio_seconds(path):
    """Length of a sound file in seconds."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    if not m or "Audio:" not in r.stderr:
        raise RuntimeError("That file has no readable sound.")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def last_frame(video, out_png):
    """Save the very last frame of a clip as a PNG."""
    out_png = Path(out_png)
    out_png.unlink(missing_ok=True)
    for seek in (["-sseof", "-2"], []):  # the fallback decodes the whole (short) clip
        try:
            _run([*seek, "-i", str(video), "-map", "0:v:0", "-update", "1", str(out_png)])
        except RuntimeError:
            if not seek:
                raise
        if out_png.exists() and out_png.stat().st_size:
            return out_png
    raise RuntimeError(f"Could not read the last frame of {Path(video).name}.")


def probe(video):
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(video)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    size = re.search(r"Video:.*?[ ,](\d{2,5})x(\d{2,5})", r.stderr)
    dur = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    if not size or not dur:
        raise RuntimeError(f"Can't read video file {Path(video).name}.")
    h, m, s = dur.groups()
    return {"width": int(size.group(1)), "height": int(size.group(2)),
            "seconds": int(h) * 3600 + int(m) * 60 + float(s), "audio": "Audio:" in r.stderr}


def join(clips, out, fade=0.0, music=None, music_db=-18.0):
    """clips: list of (path, drop_first_frame). Re-encodes into one MP4 with audio.

    fade: seconds of dip to black at the joins (each clip fades out and the next fades in; the film keeps its length).
    music: a sound file laid under the whole film (looped, lowered by music_db, ducked under speech, faded out at the end).
    """
    infos = [probe(p) for p, _ in clips]
    W, H = infos[0]["width"] // 2 * 2, infos[0]["height"] // 2 * 2
    args, graph, labels = [], [], ""
    total = 0.0
    n = len(clips)
    for i, ((path, drop), info) in enumerate(zip(clips, infos)):
        args += ["-i", str(path)]
        skip = 1 / FPS if drop else 0
        dur = max(0.1, info["seconds"] - skip)
        total += dur
        f = min(float(fade or 0), dur / 2.5)
        vf = ""
        if f > 0.05:
            if i > 0:
                vf += f",fade=t=in:st=0:d={f:.3f}"
            if i < n - 1:
                vf += f",fade=t=out:st={max(0.0, dur - f):.3f}:d={f:.3f}"
        graph.append(f"[{i}:v:0]fps={FPS},trim=start_frame={1 if drop else 0},setpts=PTS-STARTPTS,"
                     f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,"
                     f"setsar=1,format=yuv420p{vf}[v{i}]")
        af = ""
        if f > 0.05:
            if i > 0:
                af += f",afade=t=in:st=0:d={f:.3f}"
            if i < n - 1:
                af += f",afade=t=out:st={max(0.0, dur - f):.3f}:d={f:.3f}"
        if info["audio"]:
            graph.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,atrim=start={skip:.6f},"
                         f"asetpts=PTS-STARTPTS,apad,atrim=duration={dur:.6f}{af}[a{i}]")
        else:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.6f}{af}[a{i}]")
        labels += f"[v{i}][a{i}]"
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
        graph.append(f"{labels}concat=n={n}:v=1:a=1[v][speech]")
        graph.append("[speech]asplit=2[sp][key]")
        graph.append(f"[{n}:a:0]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={total:.3f},"
                     f"volume={float(music_db):.1f}dB,afade=t=in:d=2,afade=t=out:st={max(0.0, total - 3):.3f}:d=3[bed]")
        graph.append("[bed][key]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=500[duck]")
        graph.append("[sp][duck]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        graph.append(f"{labels}concat=n={n}:v=1:a=1[v][a]")
    _run([*args, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
          "-crf", "16", "-preset", "medium", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    return out


def enhance(src, out, factor=2.0):
    """Upscale a clip with a Lanczos resize and a light sharpen (plain ffmpeg, not an AI upscaler). Sound is kept."""
    info = probe(src)
    w = int(round(info["width"] * factor / 2)) * 2
    h = int(round(info["height"] * factor / 2)) * 2
    _run(["-i", str(src), "-vf", f"scale={w}:{h}:flags=lanczos,unsharp=5:5:0.6:5:5:0.0", "-c:v", "libx264", "-crf", "15",
          "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(out)])
    return out
