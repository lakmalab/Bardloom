"""Prompt format for the P-H3 image model (p-h3-image, MiniMax H3 based).

Follows MiniMax's own "edit" prompt guide (h3-image-prompt-writing / edit-en): ONE continuous plain paragraph, in this
order: (1) define each referenced element as a numbered Subject and cite its <Picture N>; (2) open the target with
"The target image", state the result, fix the canvas, and give each Subject's relationship (fully preserved, partially
preserved, attribute transfer, weak reference); (3) describe the changed or new details as the resulting visual state,
not as editing commands, and stop once the result is specified. No section labels. The ComfyUI node adds
"Edit <Picture 1>. " in front of a prompt that does not already start with it. Everything about the layout lives here.
"""
import re

import h3

HYPE = ["stunning", "epic", "cinematic", "vibrant", "hyper-detailed", "hyperdetailed", "8k", "masterpiece",
        "breathtaking", "ultra-realistic", "hyper-realistic"]


def clean(text):
    """Remove the words the model's guide says to avoid."""
    out = text
    for w in HYPE:
        out = re.sub(rf"(?<![\w-]){re.escape(w)}(?![\w-])\s*", "", out, flags=re.I)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([,.;:])", r"\1", out)
    out = re.sub(r"(,\s*){2,}", ", ", out)
    return out.strip(" ,;")


def shorten(text, limit=380):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[:end + 1] if end > 120 else cut.rsplit(" ", 1)[0]).strip()


def brief(proj, beat, names, follows, scene_text, style, who, canvas=""):
    """Build the prompt as one paragraph, following the model's edit guide.

    names: what each connected picture is, in order (<Picture 1>, <Picture 2>...). None = the previous image.
    who(ref) describes a person ("young man"), supplied by the app. canvas: e.g. "vertical 9:16" or "" to keep the base.
    """
    pic = {n.lower(): i + 1 for i, n in enumerate(names) if n}
    chosen = []  # the people and places ticked for this scene, each once
    for rid in beat.get("refs", []):
        r0 = next((x for x in proj["refs"] if x["id"] == rid), None)
        for r in (h3.expand_ref(r0) if r0 else []):
            if r["name"].lower() not in [c["name"].lower() for c in chosen]:
                chosen.append(r)
    people = [c for c in chosen if c.get("kind") != "place"]
    key = lambda c: c.get("pic_key", c["name"]).lower()  # a group photo is one picture for several people
    places = [c for c in chosen if c.get("kind") == "place" and key(c) in pic]
    ordered = people + places  # a place without its own picture is just described in words
    tag = {c["name"].lower(): f"<Subject {k + 1}>" for k, c in enumerate(ordered)}
    first = {}
    for c in people:
        w = c["name"].split()
        if w and sum(1 for p in people if p["name"].split()[:1] == w[:1]) == 1:
            first[w[0].lower()] = tag[c["name"].lower()]
    allnames = {**tag, **first}

    def tagged(text):
        if not allnames:
            return text
        pattern = "|".join(re.escape(n) for n in sorted(allnames, key=len, reverse=True))
        return re.sub(rf"(?<!\w)(?:{pattern})(?!\w)", lambda m: allnames[m.group(0).lower()], text, flags=re.I)

    defs, rel = [], []
    for c in ordered:
        t = tag[c["name"].lower()]
        look = f", {c['look'].strip().rstrip('.')}" if c.get("look", "").strip() else ""
        p = pic.get(key(c))
        if c.get("kind") == "place":
            defs.append(f"{t} is the {c['name']} environment in <Picture {p}>{look}.")
            rel.append(f"{t} is partially preserved: the architecture, furnishings, materials and colours from "
                       f"<Picture {p}> remain, while the viewpoint and framing change.")
            continue
        src = f"<Picture {p}>" if p else "<Picture 1>"
        bp = pic.get(c["name"].lower() + " (outfit)")
        defs.append(f"{t} is {c['name']}, the {who(c)} in {src}{look}."
                    + (f" The full outfit of {t} is shown in <Picture {bp}>." if bp else ""))
        if bp:
            rel.append(f"{t} is partially preserved: the face, facial structure, skin tone and hair from {src} remain, "
                       f"and the complete outfit from <Picture {bp}> (every garment, accessory, colour and shade, including "
                       f"any dupatta, scarf or jacket) is worn exactly as shown, while pose and expression change as described below.")
        else:
            rel.append(f"{t} is partially preserved: the face, facial structure, skin tone and hair from {src} remain, "
                       f"while pose, expression and clothing change as described below.")
    summary = tagged((beat.get("action") or beat.get("summary") or beat.get("title") or "a single moment").strip()).rstrip(".")
    if follows:
        frame = f", keeping the canvas of <Picture 1>" if not canvas else f", on a {canvas} canvas"
        rel.insert(0, "The location, objects, colours, clothing and light carry over from <Picture 1>, while the poses, "
                      "framing and the moment change.")
    else:
        frame = f", on a {canvas} canvas" if canvas else ""
    out = [*defs, f"The target image is a single still photograph{frame}: {summary}.", *rel]
    body = tagged(scene_text.strip())
    if body:
        out.append("In the result: " + body.rstrip() + ("" if body.rstrip().endswith((".", "!", "?")) else "."))
    if style:
        out.append(style.rstrip() + ("" if style.rstrip().endswith(".") else "."))
    return " ".join(x.strip() for x in out if x.strip())
