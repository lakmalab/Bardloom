"""Ideogram 4.0 JSON prompts.

Ideogram 4.0 reads a prompt written as JSON (pasted as plain text, no code fences):

  high_level_description        required, one or two sentences
  style_description             optional: aesthetics, lighting, photo | art_style, medium, color_palette
  compositional_deconstruction  required: background (first), then elements
    obj  element: type, bbox, desc, color_palette
    text element: type, bbox, text, desc, color_palette
  bbox = [y_min, x_min, y_max, x_max], integers 0-1000, Y first (optional)

Source: https://docs.ideogram.ai/prompting/json-prompting
"""
import json
import re

HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
STYLE_KEYS_PHOTO = ["aesthetics", "lighting", "photo", "medium", "color_palette"]
STYLE_KEYS_ART = ["aesthetics", "lighting", "medium", "art_style", "color_palette"]
MAX_CHARS = 9000  # the prompt box takes 10 000 on the newer models; long JSON can lose its last elements


def parse(text):
    """Find a JSON object in the writer's text (code fences and chatter around it are removed). None if there is none."""
    if isinstance(text, dict):
        return text
    s = str(text or "").strip()
    if not s:
        return None
    s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s).strip()
    i = s.find("{")
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(s[i:])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _colors(v, limit):
    out = []
    for c in v if isinstance(v, list) else []:
        m = HEX.match(str(c).strip())
        if m:
            col = "#" + m.group(1).upper()
            if col not in out:
                out.append(col)
    return out[:limit]


def _bbox(v):
    """[y_min, x_min, y_max, x_max] on a 0-1000 grid, or None when it is not usable."""
    try:
        y0, x0, y1, x1 = [int(round(float(x))) for x in v]
    except (TypeError, ValueError):
        return None
    y0, y1 = sorted((max(0, min(1000, y0)), max(0, min(1000, y1))))
    x0, x1 = sorted((max(0, min(1000, x0)), max(0, min(1000, x1))))
    if y1 - y0 < 20 or x1 - x0 < 20:
        return None
    return [y0, x0, y1, x1]


def _s(v):
    return " ".join(str(v or "").split())


def normalize(data, style="", boxes=False):
    """Return the prompt as a dict in the order and shape Ideogram expects. Unknown keys are dropped.

    style: the film's look as plain words, used only when the writer gave no style_description.
    boxes: keep the writer's bbox values (False removes them and lets the model place everything).
    """
    d = data if isinstance(data, dict) else {}
    comp = d.get("compositional_deconstruction") if isinstance(d.get("compositional_deconstruction"), dict) else {}
    out = {"high_level_description": _s(d.get("high_level_description"))}

    sd = d.get("style_description") if isinstance(d.get("style_description"), dict) else {}
    st = {}
    use_photo = bool(_s(sd.get("photo"))) or (not _s(sd.get("art_style")) and
                                               _s(sd.get("medium")).lower() in ("", "photograph", "photo", "photography"))
    keys = STYLE_KEYS_PHOTO if use_photo else STYLE_KEYS_ART
    for k in keys:
        if k == "color_palette":
            pal = _colors(sd.get(k), 16)
            if pal:
                st[k] = pal
        elif _s(sd.get(k)):
            st[k] = _s(sd[k])
    if use_photo and st:
        st["medium"] = "photograph"
    if not st and _s(style):
        st = {"aesthetics": _s(style)[:300], "medium": "photograph"}
        st = {k: st[k] for k in STYLE_KEYS_PHOTO if k in st}
    if st:
        out["style_description"] = st

    elems = []
    for e in comp.get("elements") if isinstance(comp.get("elements"), list) else []:
        if not isinstance(e, dict):
            continue
        is_text = str(e.get("type", "obj")).lower() == "text" and _s(e.get("text"))
        item = {"type": "text" if is_text else "obj"}
        bb = _bbox(e.get("bbox")) if boxes else None
        if bb:
            item["bbox"] = bb
        if is_text:
            item["text"] = str(e["text"]).strip()
        desc = _s(e.get("desc"))
        if not desc and not is_text:
            continue
        item["desc"] = desc
        pal = _colors(e.get("color_palette"), 5)
        if pal:
            item["color_palette"] = pal
        elems.append(item)
    out["compositional_deconstruction"] = {"background": _s(comp.get("background")), "elements": elems}
    return out


def from_plain(text, style=""):
    """A writer that ignored the format and gave plain words: keep them as the description and the background."""
    t = _s(text)
    return normalize({"high_level_description": t[:400],
                      "compositional_deconstruction": {"background": t[:900], "elements": []}}, style)


def dumps(d):
    """Readable JSON; short lists (bbox, colours) stay on one line."""
    text = json.dumps(d, ensure_ascii=False, indent=2)
    return re.sub(r"\[\s+([^\[\]{}]*?)\s+\]", lambda m: "[" + re.sub(r"\s*\n\s*", " ", m.group(1)) + "]", text)


def coerce(value, style="", boxes=False):
    """Anything the writer returned for image_prompt (object, JSON text, plain words) -> canonical JSON text."""
    obj = parse(value)
    if obj is None:
        return dumps(from_plain(value, style)) if _s(value) else ""
    return dumps(normalize(obj, style, boxes))


def for_model(text, style="", boxes=False):
    """The final prompt text sent to the image model: validated JSON, never longer than the limit."""
    obj = parse(text)
    d = normalize(obj, style, boxes) if obj is not None else from_plain(text, style)
    s = dumps(d)
    while len(s) > MAX_CHARS and d["compositional_deconstruction"]["elements"]:
        d["compositional_deconstruction"]["elements"].pop()  # least important elements come last
        s = dumps(d)
    return s


def problems(text):
    """Short plain-English warnings for the prompt box (empty list = looks fine)."""
    obj = parse(text)
    if obj is None:
        return ["This is not JSON, so the app will wrap your words into a minimal JSON prompt."]
    out = []
    if not _s(obj.get("high_level_description")):
        out.append("high_level_description is missing: without it Ideogram reads the whole prompt as plain text.")
    comp = obj.get("compositional_deconstruction")
    if not isinstance(comp, dict) or not _s(comp.get("background")):
        out.append("compositional_deconstruction.background is missing.")
    if not isinstance(comp, dict) or not comp.get("elements"):
        out.append("There are no elements. List the people and the main objects.")
    return out


def people_in(text):
    """How many obj elements look like people (used for a quick sanity check only)."""
    obj = parse(text) or {}
    comp = obj.get("compositional_deconstruction") or {}
    pat = re.compile(r"\b(man|woman|boy|girl|person|people|men|women|child|teen|lady|gentleman)\b", re.I)
    return sum(1 for e in comp.get("elements", []) if isinstance(e, dict) and pat.search(str(e.get("desc", ""))))
