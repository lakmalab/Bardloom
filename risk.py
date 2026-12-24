"""Which scenes are most likely to fail as a clip, so they can be tested first as cheap drafts."""
import re

import h3

HARD_MOVES = {"tracking", "handheld", "orbit", "crane up"}
# hands and objects, falls, rides, running: the actions video models get wrong most often
HAND_ACTION = re.compile(
    r"\b(hands?\s+(?:him|her|them|over)|holds?\s+out|picks?\s+up|pours?|repairs?|slides?|opens?\s+the|writes?|sketch\w*|"
    r"rides?|riding|falls?|runs?|running|embrac\w*|holds?\s+(?:his|her)\s+face|takes?\s+(?:the|a)\s|puts?\s+down|"
    r"slaps?|grabs?|hangs?\s+up|takes?\s+down|pays?\s+for|scatter\w*)\b", re.I)


def _seconds(proj, beat):
    try:
        v = int(float(beat.get("seconds")))
        if 2 <= v <= 30:
            return v
    except (TypeError, ValueError):
        pass
    return int(proj.get("clip_seconds") or 8)


def assess(proj, beat):
    """{'score': n, 'level': 'high|medium|low', 'why': [short reasons]}"""
    why, score = [], 0

    def add(points, text):
        nonlocal score
        score += points
        why.append(text)

    people = [c for c in beat.get("characters", []) or []]
    if len(people) >= 3:
        add(2, f"{len(people)} people in one clip")
    if beat.get("move") in HARD_MOVES:
        add(2, f"{beat['move']} camera move")
    text = " ".join([beat.get("action") or "", beat.get("summary") or ""])
    if HAND_ACTION.search(text):
        add(2, "hands or objects in action")
    if beat.get("key_scene"):
        add(2, "marked as a key scene")
    try:
        rows = h3.parse_dialogue(beat.get("dialogue", ""))
    except RuntimeError:
        rows = []
    if len({r[0].lower() for r in rows}) >= 2:
        add(1, "two people speak in one clip")
    if rows:
        words = sum(len(r[2].split()) for r in rows)
        limit = max(8, round(2.2 * _seconds(proj, beat)))
        if words >= 0.85 * limit:
            add(1, "dialogue fills the whole clip")
    ages = {str(v).lower() for v in (beat.get("ages") or {}).values()}
    if ages & {"child", "teen"}:
        add(1, "a child or teen is in this scene")
    if len(beat.get("refs") or []) >= 6:
        add(1, "many reference pictures")
    level = "high" if score >= 3 else "medium" if score == 2 else "low"
    return {"score": score, "level": level, "why": why}


def stamp(proj):
    for b in proj.get("beats", []):
        b["risk"] = assess(proj, b)
