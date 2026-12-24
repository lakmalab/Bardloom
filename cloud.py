"""Cloud rendering, so the app works without a strong PC.

Video: fal.ai, MiniMax H3 reference-to-video (https://fal.ai/models/minimax/h3/reference-to-video).
Stills: the Ideogram API (https://developer.ideogram.ai/api-reference/generate-images/generate-v3).

Nothing here touches the project files or the config file: app.py passes in the "cloud" settings and handles the
spending total. Prices are the ones the providers listed on 17-18 Dec 2026. They change, so every price can be
overridden in Setup (cloud.prices).
"""
import base64
import json
import math
import mimetypes
import re
import time
from pathlib import Path

import requests

import ideogram

FAL_QUEUE = "https://queue.fal.run"
FAL_UPLOAD = "https://rest.alpha.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3"
IDEOGRAM_URL = "https://api.ideogram.ai/v1/ideogram-v3/generate"

DEFAULTS = {
    "video": False,              # render video on fal.ai instead of ComfyUI
    "stills": False,             # render stills on Ideogram instead of ComfyUI
    "video_model": "h3",
    "draft_res": "480P",
    "final_res": "2K",
    "aspect": "16:9",
    "expansion": "disabled",     # the app writes its own full prompt, so the provider should not rewrite it
    "ideogram_speed": "DEFAULT",
    "ideogram_max_refs": 1,      # the API takes one character reference
    "cap": 0.0,                  # dollars; 0 means no cap
    "spent": 0.0,                # dollars counted so far (this app's own count, not the provider's bill)
    "fal_key": "",
    "ideogram_key": "",
    "prices": {},                # overrides, e.g. {"h3:2K": 0.13, "still": 0.06}
    "fal_queue": FAL_QUEUE,
    "fal_upload": FAL_UPLOAD,
    "ideogram_url": IDEOGRAM_URL,
}

VIDEO_MODELS = {
    "h3": {"label": "MiniMax H3", "endpoint": "minimax/h3/reference-to-video",
           "prices": {"480P": 0.05, "768P": 0.06, "2K": 0.13, "4K": 0.16},
           "min": 5, "max": 15, "expansion": ("disabled", "fast", "balanced", "quality"),
           "free_images": 5, "extra_image": 0.08},
    "h3-turbo": {"label": "MiniMax H3 Max Turbo", "endpoint": "minimax/h3-max-turbo/reference-to-video",
                 "prices": {"480P": 0.05, "768P": 0.08, "1080P": 0.16},
                 "min": 1, "max": 15, "expansion": ("disabled", "balanced", "quality"),
                 "free_images": 99, "extra_image": 0.0},
}
ASPECTS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
STILL_PRICE = {"TURBO": 0.03, "DEFAULT": 0.06, "QUALITY": 0.09, "FLASH": 0.03}  # Ideogram 3.0, from the credit table
IDEOGRAM_RATIOS = ["1x3", "1x2", "9x16", "10x16", "2x3", "3x4", "4x5", "1x1", "5x4", "4x3", "3x2", "16x10", "16x9", "2x1", "3x1"]
MAX_SECONDS_WAIT = 3 * 3600
POLL_SECONDS = 3.0


class CloudError(RuntimeError):
    pass


class Cancelled(Exception):
    """The person cancelled the job while it waited on the provider (app.Cancelled is a subclass)."""


def settings(c):
    """The saved cloud settings with every missing value filled in."""
    out = json.loads(json.dumps(DEFAULTS))
    out.update({k: v for k, v in (c or {}).items() if k in DEFAULTS})
    if out["video_model"] not in VIDEO_MODELS:
        out["video_model"] = "h3"
    return out


def model_of(c):
    return VIDEO_MODELS[settings(c)["video_model"]]


# --------------------------------------------------------------------------- prices
def check_resolution(c, res):
    m = model_of(c)
    if res not in m["prices"]:
        raise CloudError(f"{m['label']} offers {', '.join(m['prices'])}. Pick one of those in Setup (you chose {res}).")
    return res


def clip_length(c, seconds):
    """Seconds the provider is asked for: whole seconds inside the model's own range."""
    m = model_of(c)
    return int(min(m["max"], max(m["min"], math.ceil(float(seconds)))))


def per_second(c, res):
    s = settings(c)
    over = s["prices"].get(f"{s['video_model']}:{res}")
    return float(over) if over is not None else model_of(c)["prices"][res]


def video_cost(c, res, seconds, n_images=0):
    """Dollars for one clip: seconds x price per second, plus any pictures beyond the free ones."""
    m = model_of(c)
    extra = max(0, int(n_images) - m["free_images"]) * m["extra_image"]
    return round(clip_length(c, seconds) * per_second(c, res) + extra, 4)


def still_cost(c):
    s = settings(c)
    over = s["prices"].get("still")
    return float(over) if over is not None else STILL_PRICE.get(s["ideogram_speed"], 0.06)


def estimate(c, items):
    """What scenes would cost as drafts and as finals. items: [(seconds, number of pictures)] per scene."""
    s = settings(c)
    draft = sum(video_cost(c, s["draft_res"], sec, n) for sec, n in items)
    final = sum(video_cost(c, s["final_res"], sec, n) for sec, n in items)
    return {"draft": round(draft, 2), "final": round(final, 2), "both": round(draft + final, 2)}


def check_budget(c, cost, pending=0.0):
    """Raise when this render would take the running total over the cap (a cap of 0 means no cap)."""
    s = settings(c)
    cap = float(s["cap"] or 0)
    if cap > 0 and float(s["spent"]) + float(pending) + cost > cap + 1e-9:
        raise CloudError(f"Spending cap reached: ${float(s['spent']) + float(pending):.2f} spent of ${cap:.2f}. "
                         f"Raise the cap in Setup > Cloud rendering to go on.")


# --------------------------------------------------------------------------- helpers
def _need_key(c, name):
    key = str(settings(c)[name] or "").strip()
    if not key:
        label = "fal.ai" if name == "fal_key" else "Ideogram"
        raise CloudError(f"Add your {label} key in Setup > Cloud rendering first.")
    return key


def _detail(r):
    try:
        j = r.json()
    except Exception:
        return r.text[:300]
    d = j.get("detail") or j.get("error") or j.get("message") or j
    if isinstance(d, list):
        d = "; ".join(str(x.get("msg", x)) if isinstance(x, dict) else str(x) for x in d)
    return str(d)[:300]


def _check(r, who):
    if r.status_code in (401, 403):
        raise CloudError(f"{who} did not accept your key ({r.status_code}). Check it in Setup. {_detail(r)}".strip())
    if r.status_code == 402:
        raise CloudError(f"{who} says the account has no credit left. {_detail(r)}".strip())
    if r.status_code == 429:
        raise CloudError(f"{who} says too many requests. Wait a minute and try again.")
    if r.status_code >= 400:
        raise CloudError(f"{who} refused the request ({r.status_code}): {_detail(r)}")


def _post(url, who, **kw):
    try:
        return requests.post(url, timeout=kw.pop("timeout", 120), **kw)
    except requests.RequestException as e:
        raise CloudError(f"Can't reach {who}: {e.__class__.__name__}.")


def _get(url, who, **kw):
    try:
        return requests.get(url, timeout=kw.pop("timeout", 120), **kw)
    except requests.RequestException as e:
        raise CloudError(f"Can't reach {who}: {e.__class__.__name__}.")


def translate_prompt(text):
    """The ComfyUI prompt names pictures <Picture 2> and subjects <Subject 1>. fal.ai calls the pictures
    'Image 2' and the audio 'Audio 1', so the angle brackets go."""
    text = re.sub(r"<Picture (\d+)>", r"Image \1", text)
    text = re.sub(r"<Audio (\d+)>", r"Audio \1", text)
    return re.sub(r"<Subject (\d+)>", r"Subject \1", text)


# --------------------------------------------------------------------------- fal.ai
def fal_upload(c, path):
    """Put a picture or sound on fal's storage and return its URL. Falls back to a data URI if storage is refused."""
    s = settings(c)
    key = _need_key(c, "fal_key")
    path = Path(path)
    data = path.read_bytes()
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    r = _post(s["fal_upload"], "fal.ai", headers={"Authorization": f"Key {key}"},
              json={"content_type": ctype, "file_name": path.name}, timeout=60)
    if r.status_code in (401, 403):
        _check(r, "fal.ai")
    if r.status_code < 300:
        try:
            j = r.json()
            put = requests.put(j["upload_url"], data=data, headers={"Content-Type": ctype}, timeout=300)
            if put.status_code < 300:
                return j["file_url"]
        except (requests.RequestException, KeyError, ValueError):
            pass
    if ctype.startswith("image/") or ctype.startswith("audio/"):  # last resort: the file travels inside the request
        return f"data:{ctype};base64,{base64.b64encode(data).decode()}"
    raise CloudError(f"fal.ai would not take the file {path.name}.")


def fal_args(c, prompt, seconds, res, images, audios=(), seed=None, aspect=None):
    s = settings(c)
    m = model_of(c)
    args = {"prompt": translate_prompt(prompt), "duration": clip_length(c, seconds), "resolution": res,
            "aspect_ratio": aspect if aspect in ASPECTS else s["aspect"] if s["aspect"] in ASPECTS else "16:9"}
    args["prompt_expansion_mode"] = s["expansion"] if s["expansion"] in m["expansion"] else "disabled"
    if images:
        args["reference_image_urls"] = list(images)
    if audios:
        args["reference_audio_urls"] = list(audios)
    if seed is not None:
        args["seed"] = int(seed)
    return args


def fal_video(c, args, job=None, poll=None):
    """Send one clip to fal's queue, wait for it and return (mp4 bytes, request id). Honours job['cancel']."""
    poll = poll or POLL_SECONDS
    s = settings(c)
    key = _need_key(c, "fal_key")
    head = {"Authorization": f"Key {key}"}
    url = s["fal_queue"].rstrip("/") + "/" + model_of(c)["endpoint"]
    r = _post(url, "fal.ai", headers=head, json=args, timeout=120)
    _check(r, "fal.ai")
    sub = r.json()
    status_url, result_url = sub.get("status_url"), sub.get("response_url")
    if not status_url or not result_url:
        raise CloudError("fal.ai gave no status link for the render.")
    t0 = time.time()
    last = ""
    while True:
        if job is not None and job.get("cancel"):
            if sub.get("cancel_url"):
                try:
                    requests.put(sub["cancel_url"], headers=head, timeout=15)
                except requests.RequestException:
                    pass
            raise Cancelled()
        sr = _get(status_url, "fal.ai", headers=head, timeout=60)
        _check(sr, "fal.ai")
        st = sr.json()
        state = str(st.get("status", "")).upper()
        if job is not None and state != last:
            last = state
            pos = st.get("queue_position")
            job["message"] = ("Waiting in fal.ai's queue" + (f" (place {pos})" if pos not in (None, "") else "")
                              if state == "IN_QUEUE" else "fal.ai is rendering")
        if state == "COMPLETED":
            break
        if state in ("FAILED", "ERROR", "CANCELLED"):
            raise CloudError("fal.ai could not make this clip: " + str(st.get("error") or st.get("detail") or state))
        if time.time() - t0 > MAX_SECONDS_WAIT:
            raise CloudError("Timed out waiting for fal.ai.")
        time.sleep(poll)
    rr = _get(result_url, "fal.ai", headers=head, timeout=120)
    _check(rr, "fal.ai")
    out = rr.json()
    video = (out.get("video") or (out.get("data") or {}).get("video") or {}) if isinstance(out, dict) else {}
    link = video.get("url")
    if not link:
        raise CloudError("fal.ai finished but returned no video.")
    if job is not None:
        job["message"] = "Downloading the clip"
    dr = _get(link, "fal.ai", timeout=600)
    if dr.status_code >= 400 or not dr.content:
        raise CloudError(f"The clip could not be downloaded from fal.ai ({dr.status_code}).")
    return dr.content, sub.get("request_id", "")


# --------------------------------------------------------------------------- Ideogram
def plain_prompt(text, style=""):
    """The API takes plain words. The app's own Ideogram prompts are JSON, so turn them into sentences."""
    obj = ideogram.parse(text)
    if obj is None:
        return " ".join(str(text or "").split())
    d = ideogram.normalize(obj, style, False)
    comp = d.get("compositional_deconstruction", {})
    parts = [d.get("high_level_description", ""), comp.get("background", "")]
    for e in comp.get("elements", []):
        if e.get("type") == "text":
            parts.append(f'Text reading "{e.get("text", "")}". {e.get("desc", "")}')
        else:
            parts.append(e.get("desc", ""))
    st = d.get("style_description", {})
    parts.append(" ".join(str(v) for k, v in st.items() if k != "color_palette"))
    return " ".join(" ".join(p.split()) for p in parts if p and p.strip())


def nearest_ratio(width, height):
    want = (float(width) / float(height)) if width and height else 16 / 9
    best = min(IDEOGRAM_RATIOS, key=lambda r: abs(math.log((int(r.split("x")[0]) / int(r.split("x")[1])) / want)))
    return best


def ideogram_image(c, prompt, width=None, height=None, character=None, seed=None):
    """One still from the Ideogram API: returns (image bytes, extension). `character` is one reference picture path."""
    s = settings(c)
    key = _need_key(c, "ideogram_key")
    fields = {"prompt": prompt, "aspect_ratio": nearest_ratio(width, height), "rendering_speed": s["ideogram_speed"],
              "num_images": "1", "magic_prompt": "OFF"}
    if seed is not None:
        fields["seed"] = str(int(seed) % 2147483647)
    files = None
    if character:
        p = Path(character)
        files = [("character_reference_images", (p.name, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "image/png"))]
    r = _post(s["ideogram_url"], "Ideogram", headers={"Api-Key": key}, data=fields, files=files or None, timeout=300)
    _check(r, "Ideogram")
    data = r.json().get("data") or []
    if not data or not data[0].get("url"):
        raise CloudError("Ideogram returned no picture.")
    if data[0].get("is_image_safe") is False:
        raise CloudError("Ideogram's safety check held back this picture. Change the prompt and try again.")
    dr = _get(data[0]["url"], "Ideogram", timeout=120)
    if dr.status_code >= 400 or not dr.content:
        raise CloudError(f"The picture could not be downloaded from Ideogram ({dr.status_code}).")
    ext = ".jpg" if dr.content[:3] == b"\xff\xd8\xff" else ".webp" if dr.content[:4] == b"RIFF" else ".png"
    return dr.content, ext
