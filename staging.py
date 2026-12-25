"""Staging: where the set's furniture is, where each person stands and faces, and how shots vary.

The writer decides these once per scene (a run of beats in the same place). This module turns its answer into fixed
values and then into plain sentences that are copied word for word into every still and video prompt of the scene,
so people keep their sides of the frame (the 180-degree rule) and the room keeps its layout.
"""
import re

SIZES = ["establishing wide", "wide", "medium", "medium close-up", "close-up", "over-the-shoulder", "insert"]
ANGLES = ["eye level", "low angle", "high angle"]
MOVES = ["static", "push in", "pull out", "pan left", "pan right", "tilt up", "tilt down", "tracking", "handheld", "crane up", "orbit"]
TYPES = ["single", "two-shot", "group", "over-the-shoulder", "point of view", "insert"]
SIDES = ["left", "centre", "right"]
DEPTHS = ["foreground", "midground", "background"]
FACING = ["left", "right", "camera", "away"]

_SIZE_WORDS = [  # checked in this order
    ("establishing", "establishing wide"), ("over the shoulder", "over-the-shoulder"), ("over-the-shoulder", "over-the-shoulder"),
    ("ots", "over-the-shoulder"), ("insert", "insert"), ("detail", "insert"), ("cutaway", "insert"),
    ("extreme close", "close-up"), ("medium close", "medium close-up"), ("mcu", "medium close-up"),
    ("close", "close-up"), ("cu", "close-up"), ("wide", "wide"), ("long shot", "wide"), ("full", "wide"),
    ("two-shot", "medium"), ("two shot", "medium"), ("medium", "medium"), ("mid", "medium"),
]
_NEXT = {"establishing wide": "medium", "wide": "medium", "medium": "medium close-up", "medium close-up": "close-up",
         "close-up": "medium", "over-the-shoulder": "medium close-up", "insert": "close-up"}


def bn(name):
    """Name without bracketed notes, lower case: 'Maya (woman)' -> 'maya'."""
    return re.sub(r"\(.*?\)", "", str(name)).strip().lower()


def shown(name):
    return re.sub(r"\(.*?\)", "", str(name)).strip()


def loc_key(location):
    """'Living room, evening' and 'living room - night' are the same set."""
    s = re.split(r"[,(]| - | – ", str(location or ""), maxsplit=1)[0]
    return " ".join(s.lower().split())


def clean_size(v):
    t = " ".join(str(v or "").lower().replace("_", " ").split())
    if t in SIZES:
        return t
    for word, size in _SIZE_WORDS:
        if re.search(r"(?<![a-z])" + re.escape(word), t):
            return size
    return ""


def clean_move(v):
    t = " ".join(str(v or "").lower().replace("_", " ").replace("-", " ").split())
    if not t:
        return ""
    if t in MOVES:
        return t
    for word, m in (("push", "push in"), ("dolly in", "push in"), ("zoom in", "push in"), ("pull", "pull out"), ("dolly out", "pull out"),
                    ("zoom out", "pull out"), ("pan left", "pan left"), ("pan right", "pan right"), ("pan", "pan right"),
                    ("tilt up", "tilt up"), ("tilt down", "tilt down"), ("tilt", "tilt up"), ("track", "tracking"), ("follow", "tracking"),
                    ("hand", "handheld"), ("crane", "crane up"), ("orbit", "orbit"), ("arc", "orbit"), ("static", "static"),
                    ("locked", "static"), ("still", "static"), ("fixed", "static")):
        if word in t:
            return m
    return ""


def clean_type(v):
    t = " ".join(str(v or "").lower().replace("_", " ").replace("-", " ").split())
    for word, m in (("over the shoulder", "over-the-shoulder"), ("ots", "over-the-shoulder"), ("two", "two-shot"), ("2", "two-shot"),
                    ("group", "group"), ("pov", "point of view"), ("point of view", "point of view"), ("insert", "insert"),
                    ("cutaway", "insert"), ("single", "single"), ("solo", "single")):
        if word in t:
            return m
    return ""


def clean_angle(v):
    t = str(v or "").lower()
    if "low" in t:
        return "low angle"
    if "high" in t or "overhead" in t or "bird" in t:
        return "high angle"
    return "eye level" if t.strip() else ""


def _pick(v, allowed, default=""):
    t = str(v or "").lower().strip()
    t = {"center": "centre", "middle": "centre", "frame left": "left", "frame right": "right", "screen left": "left",
         "screen right": "right", "viewer": "camera", "toward camera": "camera", "to camera": "camera",
         "back": "background", "front": "foreground", "mid": "midground", "middle ground": "midground"}.get(t, t)
    return t if t in allowed else default


def clean_person(d):
    d = d if isinstance(d, dict) else {}
    return {"side": _pick(d.get("side"), SIDES, "centre"), "depth": _pick(d.get("depth"), DEPTHS, "midground"),
            "facing": _pick(d.get("facing"), FACING, "camera"), "pose": " ".join(str(d.get("pose") or "").split())[:90]}


def clean_blocking(b, names=None):
    """{'Maya': {...}} with valid values. names (optional) restricts and renames to the known spellings."""
    out = {}
    known = {bn(n): shown(n) for n in names or []}
    for who, p in (b or {}).items() if isinstance(b, dict) else []:
        key = known.get(bn(who)) if names else shown(who)
        if key:
            out[key] = clean_person(p)
    return out


def scenes(beats):
    """Groups of consecutive beat indexes that share one location (an empty location continues the scene)."""
    groups, cur, last = [], [], None
    for i, b in enumerate(beats):
        k = loc_key(b.get("location"))
        if cur and (k == last or not k):
            cur.append(i)
        else:
            if cur:
                groups.append(cur)
            cur, last = [i], k
    if cur:
        groups.append(cur)
    return groups


def people_of(beats, group):
    seen, out = set(), []
    for i in group:
        for c in beats[i].get("characters", []) or []:
            if bn(c) and bn(c) not in seen:
                seen.add(bn(c))
                out.append(shown(c))
    return out


def _default_blocking(missing, taken):
    """Start positions for people the writer gave none: opposite sides, facing each other."""
    order = [("left", "right"), ("right", "left"), ("centre", "camera")]
    out, k = {}, taken
    for who in missing:
        side, facing = order[k % 3]
        out[who] = clean_person({"side": side, "facing": facing})
        k += 1
    return out


def apply_plan(proj, plan, force_sets=False):
    """Put the writer's staging plan on the beats. plan = {scene_number (1-based): {...}} as returned by the writer."""
    beats = proj["beats"]
    sets = proj.setdefault("sets", {})
    for si, group in enumerate(scenes(beats)):
        d = plan.get(si + 1)
        if not isinstance(d, dict):
            continue
        names = people_of(beats, group)
        key = loc_key(beats[group[0]].get("location"))
        text = " ".join(str(d.get("set") or "").split())
        if key and text and (force_sets or key not in sets):
            sets[key] = text[:500]
        cur = clean_blocking(d.get("blocking"), names)
        cur.update({k: v for k, v in _default_blocking([n for n in names if n not in cur], len(cur)).items()})
        per = {}
        for x in d.get("beats") or []:
            try:
                per[int(x.get("n"))] = x
            except (TypeError, ValueError, AttributeError):
                pass
        for i in group:
            x = per.get(i + 1) or {}
            for who, p in clean_blocking(x.get("changes"), names).items():
                cur[who] = p
            b = beats[i]
            b["blocking"] = {k: dict(v) for k, v in cur.items()}
            size, angle = clean_size(x.get("shot_size")), clean_angle(x.get("angle"))
            if size:
                b["shot_size"] = size
            if angle:
                b["angle"] = angle
            mv, ty = clean_move(x.get("move")), clean_type(x.get("shot_type"))
            if mv:
                b["move"] = mv
            if ty:
                b["shot_type"] = ty
    fix_variety(beats)
    for b in beats:
        b["shot"] = shot_text(b) or b.get("shot", "")


def apply_director(proj, decisions):
    """Put the director pass's choices on the beats. decisions = {beat_number (1-based): {...}}.
    A shot the person set by hand (shot_locked) is never changed. Returns how many shots changed."""
    n_changed = 0
    for i, b in enumerate(proj["beats"]):
        d = decisions.get(i + 1)
        if not isinstance(d, dict) or b.get("shot_locked"):
            continue
        size, angle = clean_size(d.get("shot_size")), clean_angle(d.get("angle"))
        mv, ty = clean_move(d.get("move")), clean_type(d.get("shot_type"))
        if size:
            b["shot_size"] = size
        if angle:
            b["angle"] = angle
        if mv:
            b["move"] = mv
        if ty:
            b["shot_type"] = ty
        try:
            sec = int(float(d.get("seconds")))
            b["seconds"] = max(3, min(20, sec))
        except (TypeError, ValueError):
            pass  # no length given: the scene keeps what it had
        cam = " ".join(str(d.get("camera") or "").split())[:200]
        if cam and not b.get("camera_hand"):
            b["camera"] = cam  # kept in step with the chosen move, so the video prompt never contradicts itself
        why = " ".join(str(d.get("why") or "").split())[:240]
        if why:
            b["shot_why"] = why
        if not b.get("angle"):
            b["angle"] = "eye level"
        b["shot"] = shot_text(b) or b.get("shot", "")
        n_changed += 1
    return n_changed


def fix_variety(beats):
    """Establishing shot when a scene opens; never three beats in a row with the same shot size."""
    for group in scenes(beats):
        first = beats[group[0]]
        if len(group) >= 2 and first.get("shot_size") in ("", None, "close-up", "insert", "over-the-shoulder", "medium close-up"):
            first["shot_size"] = "establishing wide" if len(group) >= 3 else "wide"
    prev = ["", ""]
    for b in beats:
        s = b.get("shot_size") or "medium"
        if s == prev[0] == prev[1]:
            s = _NEXT.get(s, "medium")
        b["shot_size"] = s
        if not b.get("angle"):
            b["angle"] = "eye level"
        prev = [prev[1], s]


def shot_text(b):
    return ", ".join(x for x in (b.get("shot_size"), b.get("angle"), b.get("shot_type")) if x)


def set_for(proj, b):
    return (proj.get("sets") or {}).get(loc_key(b.get("location")), "")


_SIDE = {"left": "on the left of the frame", "right": "on the right of the frame", "centre": "in the centre of the frame"}
_FACE = {"left": "facing frame left", "right": "facing frame right", "camera": "facing the camera",
         "away": "turned away from the camera"}


def text(proj, b, video=False, include_camera=True):
    """The staging as plain sentences for a prompt. Empty when nothing was planned for this beat."""
    parts = []
    layout = set_for(proj, b)
    if layout:
        parts.append(f"The room's layout never changes: {layout.rstrip('. ')}.")
    st = shot_text(b)
    if st:
        parts.append(f"Shot: {st}.")
    if video and include_camera and b.get("move"):
        parts.append("Camera: calm, steady framing with subtle natural stillness." if b["move"] == "static" else f"Camera movement: {b['move']}.")
    blk = b.get("blocking") or {}
    visible = {bn(c) for c in b.get("characters", []) or []}
    seen, off = [], []
    for who, p in blk.items():
        if bn(who) in visible or not visible:
            bits = [f"{who} is {_SIDE[p['side']]}"]
            if p.get("depth") and p["depth"] != "midground":
                bits[0] += f" ({p['depth']})"
            if p.get("pose"):
                bits.append(p["pose"].rstrip("."))
            bits.append(_FACE[p["facing"]])
            seen.append(", ".join(bits))
        elif p["side"] != "centre":
            off.append(f"{who} is just off screen to the {p['side']}")
    if seen:
        parts.append("Positions in the frame: " + "; ".join(seen) + ".")
        if off:
            parts.append("Off screen: " + "; ".join(off) + ".")
        parts.append("Keep consistent screen direction and left/right placement for the shot.")
    return " ".join(parts)


def short_text(proj, b, include_camera=True):
    """A shorter version for video prompts: shot and positions, no layout."""
    t = text(proj, b, video=True, include_camera=include_camera)
    layout = set_for(proj, b)
    return t.replace(f"The room's layout never changes: {layout.rstrip('. ')}. ", "") if layout else t


def parse_sets(text_):
    """One set per line: 'Living room: grey sofa against the left wall, window on the right...'"""
    out = {}
    for line in str(text_ or "").splitlines():
        if ":" in line:
            name, layout = line.split(":", 1)
            k = loc_key(name)
            if k and layout.strip():
                out[k] = " ".join(layout.split())[:500]
    return out


def sets_to_text(sets):
    return "\n".join(f"{k}: {v}" for k, v in (sets or {}).items())
