"""Story writer: talks to Gemini / Ollama / OpenAI-compatible servers and builds the storyboard."""
import json
import os
import re
import time

import requests

import ideogram
import staging

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
# scenes per writing call: bigger saves free-tier requests, smaller is safer for local models
BATCH = {"gemini": 5, "openai": 3, "ollama": 2}

DEFAULT_LLM = {
    "writer": "gemini",  # "gemini" | "ollama" | "openai"
    "gemini": {"model": "gemini-4-hydrogen", "api_key": "", "thinking": "low", "base": GEMINI_BASE},
    "ollama": {"url": "http://127.0.0.1:11434", "model": "director", "temperature": 0.7, "num_ctx": 16384, "reasoning": ""},
    "openai": {"url": "https://integrate.api.nvidia.com/v1", "model": "nvidia/nemotron-3-ultra-550b-a55b",
               "api_key": "", "temperature": 0.7},
    "review": False,
}


TRUNC_FILE = None  # app.py points this at data/last_cut_off_reply.txt
DEBUG_FILE = None  # app.py points this at data/last_reply.txt


def strip_think(t):
    t = re.sub(r"<think>.*?</think>", "", t or "", flags=re.S | re.I)
    t = re.sub(r"^.*?</think>", "", t, flags=re.S | re.I) if "</think>" in t else t
    return t.strip()


def parse_json(text):
    """Read the JSON object in a model reply, repairing small syntax slips (commas, quotes)."""
    text = re.sub(r"```(?:json)?", "", strip_think(text))
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    try:
        obj, _ = json.JSONDecoder(strict=False).raw_decode(text[start:])
    except ValueError:
        try:
            from json_repair import repair_json
        except ImportError:
            raise
        obj = repair_json(text[start:], return_objects=True)
    if not isinstance(obj, dict):
        raise ValueError("reply is not a JSON object")
    return obj


class Truncated(RuntimeError):
    pass


def gemini_key(llm):
    return (llm["gemini"].get("api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()


def writer_label(llm):
    w = llm["writer"]
    return f"{w}: {llm[w].get('model', '')}"


def _error_text(r):
    try:
        j = r.json()
        e = j.get("error", j)
        return (e.get("message") if isinstance(e, dict) else str(e))[:300]
    except Exception:
        return r.text[:300]


def _stream(url, body, headers, name, read_line, idle, notify=None, cancelled=None):
    """Stream a reply so long generations never hit a fixed timeout, with live progress.

    read_line(dict) -> (new_text, new_thinking, finish_reason)
    """
    waits = [15, 40]
    for attempt in range(len(waits) + 1):
        try:
            r = requests.post(url, json=body, headers=headers, timeout=(20, idle), stream=True)
        except requests.ConnectionError:
            raise RuntimeError(f"Can't reach {name}. Check the internet connection / that the server is running.")
        except requests.Timeout:
            raise RuntimeError(f"{name} sent nothing for {idle // 60} minutes. Try again or switch the Writer.")
        if r.status_code in (429, 500, 502, 503, 504) and attempt < len(waits):
            if notify:
                notify(f"{name} is busy or rate limited ({r.status_code}). Retrying in {waits[attempt]}s...")
            r.close()
            for _ in range(waits[attempt]):
                if cancelled and cancelled():
                    raise RuntimeError("Cancelled")
                time.sleep(1)
            continue
        break
    if r.status_code != 200:
        hint = " The free limit may be used up - wait, or switch the Writer." if r.status_code == 429 else ""
        raise HttpError(r.status_code, f"{name} error {r.status_code}: {_error_text(r)}{hint}")
    text, thought, finish = [], [], None
    started = shown = time.time()
    try:
        for raw in r.iter_lines(chunk_size=None):
            if cancelled and cancelled():
                raise RuntimeError("Cancelled")
            if time.time() - started > 1200:
                raise RuntimeError(f"{name} ran for 20 minutes without finishing. Try a faster model.")
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if not line.startswith("{"):
                continue
            j = json.loads(line)
            if j.get("error"):
                e = j["error"]
                raise RuntimeError(f"{name}: {e.get('message') if isinstance(e, dict) else e}")
            piece, thinking, done = read_line(j)
            text.append(piece or "")
            if thinking:
                thought.append(thinking)
            finish = done or finish
            if notify and time.time() - shown > 2:
                shown = time.time()
                n = sum(map(len, text))
                state = f"writing ({n:,} characters)" if n else ("reasoning" if thought else "waiting for response")
                if thought:
                    notify(f"{name}: {state} ({int(shown - started)}s)", "".join(thought))
                else:
                    notify(f"{name}: {state} ({int(shown - started)}s)")
    except requests.RequestException:
        raise RuntimeError(f"The connection to {name} stopped (no data for {idle // 60} minutes). Try again.")
    finally:
        r.close()
    return "".join(text), finish, "".join(thought)


class HttpError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def runaway(text):
    """True when a cut-off reply is mostly blank space or the same text over and over (the model is stuck, not long)."""
    t = str(text or "")[-600:]
    if len(t) < 300:
        return False
    return sum(ch.isspace() for ch in t) > len(t) * 0.5 or t[-150:] in t[:-150]


def _finish(text, finish, thought, name):
    if str(finish).lower() in ("length", "max_tokens"):
        stuck = runaway(text)
        if stuck:
            msg = (f"{name} got stuck repeating itself ({len(text):,} characters of it) instead of finishing. "
                   "A bigger context size will not help. Try again, lower Temperature a little in Setup > Writer, or use another model.")
        else:
            msg = (f"{name} ran out of room before finishing ({len(text):,} characters written)"
                   + (" (it spent it on thinking)" if thought and len(text) < 500 else "") + "."
                   + (" Raise Context size in Setup > Writer (32768 if your graphics card allows)." if name == "Ollama" else "")
                   + (" The context size is set when the server starts, not here. Restart it with a bigger one"
                      " (llama.cpp: -c 32768, LM Studio: Context Length)." if name == "Your local server" else ""))
        if TRUNC_FILE:
            try:
                TRUNC_FILE.write_text(text, "utf-8")
            except OSError:
                pass
        err = Truncated(msg)
        err.text, err.stuck = text, stuck
        raise err
    if text and not finish:
        raise RuntimeError(f"{name} stopped in the middle of its reply. Try again.")
    text = strip_think(text)
    if not text:
        raise RuntimeError(f"{name} returned no text ({finish or 'no reason given'})"
                           + (" - it only produced thinking." if thought else
                              ". If it refused the scene, soften it or switch the Writer."))
    return text


def _ollama_line(j):
    m = j.get("message") or {}
    return m.get("content"), m.get("thinking"), (j.get("done_reason") or "stop") if j.get("done") else None


def _openai_line(j):
    c = (j.get("choices") or [{}])[0]
    d = c.get("delta") or c.get("message") or {}
    return d.get("content"), d.get("reasoning_content") or d.get("reasoning"), c.get("finish_reason")


def _gemini_line(j):
    block = (j.get("promptFeedback") or {}).get("blockReason")
    c = (j.get("candidates") or [{}])[0]
    parts = (c.get("content") or {}).get("parts") or []
    return ("".join(p.get("text", "") for p in parts if not p.get("thought")),
            "".join(p.get("text", "") for p in parts if p.get("thought")),
            block or c.get("finishReason"))


def chat(llm, system, user, json_mode=True, notify=None, cancelled=None):
    w = llm["writer"]
    if w == "gemini":
        g = llm["gemini"]
        key = gemini_key(llm)
        if not key:
            raise RuntimeError("No Gemini API key. Open Setup -> Writer, paste your key and Save.")
        model = g["model"].strip().removeprefix("models/")
        gen = {"maxOutputTokens": 32768}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        if g.get("thinking"):
            gen["thinkingConfig"] = {"thinkingLevel": g["thinking"]}
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}], "generationConfig": gen}
        base = (g.get("base") or GEMINI_BASE).rstrip("/")
        out = _stream(f"{base}/models/{model}:streamGenerateContent?alt=sse", body, {"x-goog-api-key": key},
                      "Gemini", _gemini_line, 240, notify, cancelled)
        return _finish(*out, "Gemini")
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if w == "ollama":
        o = llm["ollama"]
        ctx = int(o["num_ctx"])
        est = int((len(system) + len(user)) / 2.5) + 300  # approximate prompt token count
        room = ctx - est
        if room < 1500:
            raise Truncated(f"Ollama's context size ({ctx:,}) is too small for this request (about {est:,} tokens just to read it). "
                            f"Raise Context size in Setup > Writer, for example to {max(32768, ctx * 2):,}.")
        body = {"model": o["model"], "messages": msgs, "stream": True,
                "think": o.get("reasoning") if o.get("reasoning") in ("low", "medium", "high") else False,
                "keep_alive": "10m",
                "options": {"temperature": o["temperature"], "num_ctx": ctx, "num_predict": max(1500, min(28672, room - 256)),
                            "repeat_penalty": 1.05}}
        if json_mode:
            body["format"] = "json"
        url = o["url"].rstrip("/") + "/api/chat"
        def ask():
            try:
                return _stream(url, body, {}, "Ollama", _ollama_line, 600, notify, cancelled)
            except HttpError as e:  # models without thinking support reject the option
                if e.status == 400 and "think" in str(e).lower() and "think" in body:
                    body.pop("think", None)
                    return _stream(url, body, {}, "Ollama", _ollama_line, 600, notify, cancelled)
                raise
        out = ask()
        try:
            return _finish(*out, "Ollama")
        except Truncated as e:
            if not (json_mode and getattr(e, "stuck", False)):
                raise
            if notify:  # forced-JSON mode makes some models loop: ask once more without it, the reply is parsed anyway
                notify("Ollama got stuck. Asking again without forced JSON...")
            body.pop("format", None)
            out = ask()
            return _finish(*out, "Ollama")
    o = llm["openai"]
    url = o["url"].rstrip("/")
    if not url.endswith("/v1"):
        url += "/v1"
    body = {"model": o["model"], "messages": msgs, "temperature": o["temperature"], "max_tokens": 16384,
            "stream": True}
    # Local LM Studio models such as Qwen expose their reasoning stream when enabled.
    # Keep this scoped to loopback servers so hosted providers are unaffected.
    if url.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")):
        body["chat_template_kwargs"] = {"enable_thinking": True}
    local = any(h in url for h in ("127.0.0.1", "localhost", "0.0.0.0", "192.168.", "10.0."))
    name = "NVIDIA" if "nvidia" in url else ("Your local server" if local else "the writer API")
    if "nemotron" in o["model"].lower():
        body["reasoning_effort"] = "none"  # long reasoning is slow and breaks JSON
    headers = {"Authorization": "Bearer " + (o.get("api_key") or "none")}
    try:
        out = _stream(url + "/chat/completions", body, headers, name, _openai_line, 300, notify, cancelled)
    except HttpError as e:
        if e.status not in (400, 422) or "reasoning_effort" not in body:
            raise
        del body["reasoning_effort"]
        out = _stream(url + "/chat/completions", body, headers, name, _openai_line, 300, notify, cancelled)
    return _finish(*out, name)


def chat_json(llm, system, user, need, notify=None, cancelled=None, tries=3):
    """Ask until we get valid JSON containing a list under `need`."""
    last = None
    for i in range(tries):
        suffix = "" if i == 0 else "\n\nIMPORTANT: reply with ONE complete, valid JSON object only."
        try:
            text = chat(llm, system, user + suffix, notify=notify, cancelled=cancelled)
        except Truncated:
            raise  # the caller retries with fewer scenes
        if DEBUG_FILE:
            try:
                DEBUG_FILE.write_text(text, "utf-8")
            except OSError:
                pass
        try:
            d = parse_json(text)
            if not isinstance(d.get(need), (list, dict)) or not d[need]:
                raise ValueError(f"'{need}' missing")
            return d
        except Exception as e:  # noqa
            last = e
    raise RuntimeError(f"The writer did not return usable JSON after {tries} tries ({last}).")


def unload_ollama(llm):
    """Free the GPU before ComfyUI renders. Harmless if Ollama isn't running."""
    o = llm["ollama"]
    url = o["url"].rstrip("/")
    try:
        running = requests.get(url + "/api/ps", timeout=3).json().get("models", [])
        for m in running:
            requests.post(url + "/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=30)
    except Exception:
        pass


# --------------------------------------------------------------------------- prompts
def fill(tpl, **kw):
    for k, v in kw.items():
        tpl = tpl.replace("@" + k + "@", str(v))
    return tpl


SYSTEM = ("You are a film director and screenwriter preparing a short film for an AI video model. "
          "You follow the writer's story faithfully: keep their events, order, characters, ending and any dialogue "
          "they wrote, while elevating visual storytelling, atmosphere, pacing, subtext and emotional resonance. "
          "Do not change their plot turns or ending. Reply with ONE valid JSON object and nothing else.")

SYSTEM_EXPAND = ("You are an award-winning screenwriter and film director turning a user's prompt, premise or short fable "
                 "into a rich, deeply cinematic screenplay ready for video generation. Honor the user's core idea, "
                 "characters, tone, visual style, ending and any explicit dialogue or notes — and build out the world, "
                 "sensory atmosphere, character desire and flaw, escalating conflict, reversals, quiet breathing moments, "
                 "subtext, recurring visual motifs and a lingering final image so it plays like a real movie, never a "
                 "rushed summary. Reply with ONE valid JSON object and nothing else.")

_SCREENPLAY_CUE = re.compile(r"(?m)^\s*(?:INT|EXT|INT/EXT|I/E)\.?\s+\S|^\s*FADE\s+(?:IN|OUT)|^\s*[A-Z][A-Z0-9 .'-]{1,24}\s*\([^)]+\)\s*$")
_STYLE_NOTE_HINT = re.compile(r"\b(palette|aspect ratio|watermarks?|subtitles?|no text|avoid photorealism|3d rendering|"
                              r"vector outlines|neon colors|linework|brush ?work|brush ?strokes?|brush painting|"
                              r"rice paper|xuan|textures?|film grain|visuals should|lighting should|overall mood|"
                              r"animation should|hand[- ]painted|hand[- ]drawn|2d animation|ink[- ]wash|watercolor|"
                              r"negative space|glossy digital|anime aesthetics|excessive detail|synthetic ai|"
                              r"color grading|calligraphy|illustrated with|muted mineral|charcoal and sumi|"
                              r"flowing brush|subtle line variation|intentional compositions|overly smooth)\b", re.I)


def story_word_count(theme):
    """Approximate word count of the actual story inside `theme` (ignoring obvious visual-style paragraphs)."""
    kept = []
    for para in re.split(r"\n\s*\n", str(theme or "").strip()):
        p = para.strip()
        if not p:
            continue
        has_quote = '"' in p or "“" in p or "”" in p
        if not has_quote and _STYLE_NOTE_HINT.search(p):
            continue
        kept.append(p)
    body = "\n\n".join(kept) if kept else str(theme or "")
    return len(re.findall(r"\S+", body))


def should_expand(proj):
    """True when the writer should develop/expand the prompt into a fuller cinematic screenplay."""
    mode = str(proj.get("expand_story") or "auto").strip().lower()
    if mode == "expand":
        return True
    if mode == "faithful":
        return False
    theme = str(proj.get("theme") or "")
    if _SCREENPLAY_CUE.search(theme):
        return False
    return story_word_count(theme) < 400


def system_for(proj):
    return SYSTEM_EXPAND if should_expand(proj) else SYSTEM


def _target_beats_for_treatment(proj):
    clip = max(3, int(proj.get("clip_seconds") or 8))
    if not proj.get("auto_length"):
        total = max(6, round(int(proj.get("duration_sec") or 120) / clip))
        return total, f"about {round(total * clip / 60, 1)} minutes ({total} clips of {clip}s)"
    words = story_word_count(proj.get("theme"))
    if words < 60:
        n = 20
    elif words < 200:
        n = 24
    else:
        n = 28
    return n, f"about {round(n * clip / 60, 1)} minutes ({n} clips of {clip}s — a rich, unhurried cinematic arc; adjust slightly if the story truly asks for more or fewer)"


def treatment_to_text(treatment):
    """Compact readable summary of a developed film treatment for downstream writer calls."""
    if not isinstance(treatment, dict) or not treatment:
        return ""
    lines = []
    if treatment.get("theme_question"):
        lines.append(f"CORE THEME: {treatment['theme_question']}")
    if treatment.get("opening_image"):
        lines.append(f"OPENING IMAGE: {treatment['opening_image']}")
    if treatment.get("closing_image"):
        lines.append(f"CLOSING IMAGE: {treatment['closing_image']}")
    motifs = treatment.get("visual_motifs") or []
    if motifs:
        lines.append("VISUAL MOTIFS (plant early, transform, pay off): " + "; ".join(str(m) for m in motifs[:4]))
    if treatment.get("sound_arc"):
        lines.append(f"SOUND ARC: {treatment['sound_arc']}")
    chars = treatment.get("characters") or []
    if chars:
        lines.append("CHARACTER ARCS & VOICES:")
        for c in chars[:8]:
            if isinstance(c, dict) and c.get("name"):
                bits = [f"{k}: {c[k]}" for k in ("want", "need", "arc", "voice") if c.get(k)]
                lines.append(f"  - {c['name']}: " + " | ".join(bits))
    acts = treatment.get("acts") or []
    if acts:
        lines.append("SEQUENCE ROADMAP:")
        for a in acts[:6]:
            if isinstance(a, dict):
                head = str(a.get("act") or a.get("title") or "Sequence").strip()
                seqs = a.get("sequences") or []
                if seqs:
                    lines.append(f"  {head}:")
                    for s in seqs[:8]:
                        if isinstance(s, dict):
                            lines.append(f"    * {s.get('title', '')} ({s.get('location', '')}) — {s.get('turn', s.get('summary', ''))}")
                        else:
                            lines.append(f"    * {s}")
                elif a.get("summary"):
                    lines.append(f"  {head}: {a['summary']}")
    return "\n".join(lines).strip()


TREATMENT = """You are developing the user's idea into a deeply cinematic film treatment BEFORE breaking it into shots.

USER'S IDEA / PROMPT (preserve its core premise, tone, characters, ending, any explicit dialogue and any style notes):
@STORY@

EXTRA NOTES: @NOTES@
VISUAL STYLE FROM USER: @STYLE@
DIALOGUE LANGUAGE: @LANG@
TARGET RUNTIME: @TARGET@
CAST PHOTOS (use these exact names when relevant):
@CAST@

YOUR JOB — TURN EVEN A SHORT IDEA INTO A REAL, MOVING MOVIE:
1. Find the emotional truth underneath the premise ("theme_question"). What does this story really say about being human?
2. Give every main character depth: what they visibly "want", what they secretly "need", their "arc" (how they change or
   refuse to change), and their "voice" (cadence, restraint, vocabulary — so everyone sounds distinct).
3. Invent concrete, filmable visual storytelling — NEVER abstract prose or filler:
   - An unforgettable "opening_image" (atmosphere, scale, weather, light) that sets the world before a single word is spoken.
   - 2-3 "visual_motifs" (recurring objects, gestures, weather, or light changes) that start one way in Act I and return
     transformed in Act III.
   - A "sound_arc" showing how sound evolves across the film (e.g. from noisy/chaotic to hushed stillness).
   - A lingering "closing_image" that echoes the opening image with new emotional meaning.
4. Build a rich 3-act sequence roadmap ("acts") paced to earn @TARGET@:
   - Act I (Setup & Hook): ground us in the world with atmosphere, show the characters in action before the turn, inciting moment.
   - Act II (Escalation & Reckoning): rising stakes, small telling moments, quiet breathing beats where nothing is said but
     everything shifts, a false peak or deepening mystery, and the emotional low point before the reveal.
   - Act III (Climax, Reveal & Aftermath): the turning truth, the emotional payoff, and 2-3 quiet beats to let it land.
   Add rich, earned scenes, sensory details, silence, and transitions that serve the user's ending — never random unrelated
   subplots and never repetitive padding.
5. In "style_bible", distill the visual medium, palette, lighting, texture, era and mood in ONE paragraph. NEVER name a
   character, NEVER mention clothes/garments, and NEVER use hype words (epic, cinematic, stunning, hyper-detailed, masterpiece).

Return JSON:
{
  "title": "...",
  "logline": "one compelling sentence",
  "style_bible": "one English paragraph: medium, texture, colour palette, light, era, mood",
  "theme_question": "one sentence on the human heart of the story",
  "opening_image": "concrete visual description of the very first shot",
  "closing_image": "concrete visual description of the very last shot",
  "visual_motifs": ["motif 1 and how it changes", "motif 2 and how it changes"],
  "sound_arc": "how the film's soundscape evolves from start to end",
  "characters": [{"name": "...", "want": "...", "need": "...", "arc": "...", "voice": "..."}],
  "acts": [
    {"act": "Act I - Setup", "sequences": [{"title": "...", "location": "place, time of day", "turn": "what happens and what shifts emotionally (2 sentences)"}]},
    {"act": "Act II - Escalation", "sequences": [...]},
    {"act": "Act III - Climax & Aftermath", "sequences": [...]}
  ]
}"""


def develop_story(llm, proj, notify=None, cancelled=None):
    """Develop a short prompt or raw idea into a full cinematic film treatment before outlining beats."""
    n, target = _target_beats_for_treatment(proj)
    user = fill(TREATMENT,
                STORY=proj["theme"],
                NOTES=proj.get("notes") or "none",
                STYLE=(proj.get("style_pref") or "").strip() or "none given — choose the medium and look that best suits this story",
                LANG=proj.get("language") or "English",
                TARGET=target,
                CAST=cast_text(proj))
    if notify:
        notify(f"Developing a cinematic story treatment (target ~{n} scenes)...")
    d = chat_json(llm, SYSTEM_EXPAND, user, "acts", notify, cancelled)
    keep = ("title", "logline", "style_bible", "theme_question", "opening_image", "closing_image",
            "visual_motifs", "sound_arc", "characters", "acts")
    return {k: d.get(k) for k in keep if d.get(k)}


TIMER_RUNTIME = ("RUNTIME: about @MIN@ minutes. Each beat becomes ONE video clip of @CLIP@ seconds. "
                 "Plan about @N@ beats (between @LO@ and @HI@).")
TIMER_FIT = "Each beat is one moment that really fits in @CLIP@ seconds. Cover the whole story from start to ending."
NARRATIVE_RUNTIME = ("NARRATIVE MODE: Build the natural cinematic beats that let this story breathe, escalate, and land "
                     "emotionally. Every beat must earn its place through a shift in emotion, atmosphere, power, tension, "
                     "or visual discovery — never repetitive filler, and never a rushed jump over key emotional moments.")
NARRATIVE_EXPAND_RUNTIME = ("CINEMATIC NARRATIVE MODE: Even if the original prompt was short, build a complete, unhurried, "
                            "feature-quality short film following the FILM TREATMENT below — aiming for roughly @TARGET_N@ "
                            "well-paced beats across all three acts so the world, atmosphere, tension, silences, and ending "
                            "truly land.")
NARRATIVE_FIT = "Cover the whole story from opening image through escalation and reckoning to a lingering final image."
SPEECH_CAP = 10  # seconds of speech that one video clip can carry
BEATRULES = """BEAT RULES (always):
1. Do NOT map beats one to one onto the "Scene X" headings or single sentences of the prompt. Think like a film editor:
   one big dramatic moment becomes several living beats:
   - Establishing atmosphere (wide, sensory, often silent — let us feel the place and weather before dialogue).
   - Approach / anticipation (a small physical action, a pause, a shift in light).
   - The spoken line or key action.
   - The silent reaction / reverse shot (where the real emotion lives).
   - A detail / motif cutaway (hands, an object, shifting light or water) to carry subtext and rhythm.
2. Aim for roughly 30-40% silent visual beats (speech_seconds = 0): establishing frames, visual storytelling, transitions,
   held glances, and emotional aftermath make a film feel genuinely cinematic rather than wall-to-wall talking.
3. Dialogue duration audit: a video clip can carry only about 8 to 10 seconds of speech (about 20 words, 2 to 3
   short sentences). Check the spoken pacing of EVERY beat and put your estimate in "speech_seconds". If the lines of a
   beat would take more than 8 to 10 seconds to say naturally, split it into several beats.
4. When you split long dialogue, change the picture instead of making a plain text cut:
   - Beat N: character A speaks (close-up or medium shot of A).
   - Beat N+1: character B reacts or answers (reverse shot).
   - Beat N+2 (when it helps): a cutaway or B-roll, a detail of an object or a reaction, to break up the flow.
   Say in each "summary" exactly which lines are spoken in that beat.
5. Plant the treatment's visual motifs early, transform them at the turning point, and let the final 2-3 beats hold the
   emotional aftermath and closing image (never rush to a hard stop right after the final spoken line).
6. Before you finalize the JSON, check that no single beat holds more than 2 to 3 short sentences of dialogue, so that it
   fits the 10-second video window."""

OUTLINE = """THE ORIGINAL IDEA / STORY:
@STORY@

@TREATMENT@
EXTRA NOTES: @NOTES@
VISUAL STYLE FROM THE WRITER OF THE STORY: @STYLE@
CAST PHOTOS (use these exact names; one line per photo, a person may have several ages):
@CAST@
@COSTUMES@
@RUNTIME@
@PART@

@BEATRULES@

STYLE RULES: choose the look and medium that best suits THIS story (live-action, 2D hand-drawn, ink-wash, watercolor,
stop-motion, etc., plus palette, light, texture, era and mood) and write it in "style_bible". If the writer of the story
gave a visual style, keep their choices faithfully and only distill them. Favor grounded, organic visuals with clear,
readable silhouettes and natural depth; no extreme close-ups, heavy bokeh or exaggerated skin texture unless a scene truly
needs one. Never put camera moves or "cinematic / epic / stunning / hyper-detailed" words in the style.
The style describes the look only. Never name a character in it and never mention clothes, garments or what anyone wears
(it is added to every clip, so one sentence about "the red of Maya's clothing" would put that detail into every scene).
Every beat is ONE continuous clip: never write "Cut to", "Smash cut" or "now wearing" inside a beat. A change of place,
time, angle or clothes is a new beat.
@FIT@

Ages: the story may show a person at different ages (childhood, youth, later). For every beat give "ages" for each
visible lead, using exactly one of: child, teen, young adult, adult, older. A change of age is always a "new_shot".
Any beat with a child or teen must be strictly age-appropriate: no romantic, sexual or body-focused content.

"link" rules:
- "continue": same place and moment, the camera carries straight on from the last frame of the previous beat.
- "new_shot": a new location, a time jump, or a deliberate cut to a different angle.
- Beat 1 is always "new_shot". Use "new_shot" at least every 3-4 beats so picture quality does not drift.

Return JSON:
{
 "title": "...",
 "logline": "one sentence",
 "style_bible": "one English paragraph: lens, colour, light, era, mood",
 "done": true,
 "beats": [{
   "title": "...",
   "summary": "2-3 sentences: concrete visual action, emotional shift, and which spoken lines (if any) belong to this beat",
   "speech_seconds": "your estimate of how many seconds the spoken lines in this beat take, as a number (0 if silent)",
   "link": "new_shot or continue",
   "characters": ["cast names visible in this beat"],
   "ages": {"cast name": "child | teen | young adult | adult | older"},
   "location": "short location name with time of day",
   "outfits": {"cast name": "outfit letter from the COSTUME LIST, for every visible character (empty object when there is no list)"},
   "wardrobe": "English: what each visible character wears. With a COSTUME LIST leave this empty; otherwise keep it identical across beats until the story changes it",
   "scene_card": {
     "positions": "who is where, facing which way",
     "just_happened": "what happened immediately before",
     "emotion": "the feeling underneath that nobody says",
     "key_object": "one everyday object or small action that carries the feeling, or empty"
   }
 }]
}"""

WRITE = """FILM: @TITLE@ - @LOGLINE@
STYLE: @STYLE@
THE ORIGINAL STORY:
@STORY@

@TREATMENT@
LEAD CAST (use these exact names):
@CAST@

WHOLE OUTLINE:
@OUTLINE@

DIALOGUE ALREADY WRITTEN JUST BEFORE THIS PART:
@PREV@

USER'S REWRITE REQUEST (follow this while keeping the story and established facts consistent):
@EXTRA@

Write the scripts for beats @FIRST@ to @LAST@ only. Their details and scene cards:
@BEATS@

DIALOGUE RULES (language: @LANG@):
- Natural spoken @LANG@, as people really talk. Use the appropriate writing system and grammar for the chosen language.
- Subtext over exposition: characters rarely state exactly what they feel or announce the moral. Let them speak around
  it, deflect, answer sideways, use concrete details, or hold a loaded pause. Keep each character's distinct voice/cadence.
- At most 2-3 short sentences and at most @WORDS@ words in total per beat: it must be spoken in under 10 seconds. Silence
  is powerful — when a beat is visual/atmospheric or a reaction hold, leave "dialogue" empty.
- If the story has more speech than that for this beat, write only the part that belongs to this beat (see its summary); the other lines belong to the neighbouring beats.
- Every reply must respond to the line before it. Keep "tum / aap / tu" consistent between two people.

DESCRIPTION RULES (English):
- "action": 50-95 words, present tense, focused on ONE clear physical arc that plays smoothly in @CLIP@ seconds.
  Write cinematic, sensory storytelling with concrete light, shadow, texture, weather and foreground/background depth.
  Write organic, lived-in motion so the video feels natural rather than stiff or AI-generated: include subtle weight
  shifts, breathing, blinks, looking before turning/speaking, anticipation before bigger moves, natural follow-through
  in hair/fabric, and gentle ambient life (wind, drifting dust, water ripples, flickering light).
- Show emotion through behavior, distance, eyes, and the key object — never name abstract feelings like "he feels sad".
- Avoid static mannequin wording ("stands still", "maintains a quiet posture", "holds a pose"). Even during a pause or
  silence, show living micro-motion (a slow exhale, fingers tightening, shoulders easing, gaze drifting).
- Consistent with the scene card positions, and never put dialogue quotes or spoken words inside "action" (speech lives
  only in "dialogue", so lines are never spoken twice). Refer to leads by their exact names.
- "camera": describe one smooth, motivated camera feel matching the emotion (gentle organic drift, slow push-in, calm
  breathing frame, subtle tracking/pan). Avoid writing "locked-off, no movement" in every shot.
- "sound": layered cinema sound design — one foreground physical sound, one distant atmospheric layer, and deliberate
  quiet/negative space when emotion peaks. Evolve the ambience with the film's sound arc (never generic filler).
- Each person is the age given in the beat's "ages"; looks, behaviour and speech must match that age. A beat with a
  child or teen stays strictly age-appropriate: no romantic, sexual or body-focused content.
- For a "continue" beat, start from exactly where the previous beat ends: same positions, clothes and light.
- When a beat has "staging", the action and the image prompt must keep every person on the side of the frame it states, facing
  the way it states, in the stated shot size, and must not move the furniture of the set layout.
@IMGRULES@

Return JSON:
{"beats": [{
  "n": 1,
  "shot": "shot size and angle",
  "action": "...",
  "camera": "one camera movement with its speed, or a still camera",
  "dialogue": [{"speaker": "exact name", "delivery": "short English acting note", "line": "..."}],
  "sound": "layered ambience, physical foley, and emotional silence — one or two sentences",
  "image_prompt": "@IMGSPEC@"
}]}"""

REVIEW = """You are the script supervisor and story editor. Check these beats of the film "@TITLE@" and fix ONLY real problems:
1. Positions: nobody is somewhere that contradicts the scene card (for example, a person on the platform looking out of the train).
2. Each spoken line answers the one before, fits what just happened, and carries subtext rather than stiff exposition.
3. @LANG@ grammar, gender and number agreement, consistent form of "you", natural spoken wording.
4. At most 2-3 short sentences and @WORDS@ words per beat (under 10 seconds of speech).
5. "continue" beats start where the previous beat ended.
6. Replace flat summary sentences or stiff mannequin poses ("stands still", "holds a pose") with living visual action and micro-motion.

STORY:
@STORY@

CAST:
@CAST@

BEATS:
@BEATS@

Return every beat in the same JSON shape, corrected where needed, plus "note": a short English note on what you changed ("" if nothing):
{"beats": [{"n": 1, "shot": "", "action": "", "camera": "", "dialogue": [{"speaker": "", "delivery": "", "line": ""}], "sound": "", "image_prompt": "", "note": ""}]}"""


IMAGE_MODEL = "qwen"  # "qwen", "ph3" or "ideogram"; app.py sets this before each job
IDEOGRAM_BOXES = False  # True: the writer also gives a bbox for each element (Setup tick box)
ORIENT = "widescreen 16:9 landscape"
HYPE_NOTE = ("Do not use these words anywhere: stunning, epic, cinematic, vibrant, hyper-detailed, 8k, masterpiece, "
             "breathtaking. Plain, concrete visual language matching the film's medium works best.")
BOXES_ON = ("Give every \"obj\" element a \"bbox\": [y_min, x_min, y_max, x_max], four whole numbers from 0 to 1000, Y first, "
            "[0, 0] is the top-left corner (for example a person standing in the left third: [150, 60, 950, 380]). "
            "People must not overlap by more than a little.")
BOXES_OFF = ("Do not use \"bbox\". Say in each \"desc\" where the element is in the frame (left, centre, right; "
             "foreground, background).")


def img_rules():
    """The image-prompt rules of the chosen image model, with the film's orientation filled in."""
    return (IMGRULES.get(IMAGE_MODEL, "").replace("@HYPE@", HYPE_NOTE).replace("@ORIENT@", ORIENT)
            .replace("@BOXES@", BOXES_ON if IDEOGRAM_BOXES else BOXES_OFF))


def img_text(v):
    """What the writer returned for an image prompt, as the text stored in the scene."""
    if IMAGE_MODEL == "ideogram":
        return ideogram.coerce(v, "", IDEOGRAM_BOXES)
    return str(v or "").strip()


IMGSPEC = {
    "qwen": "70-100 word English description of the opening still, with full appearance of everyone visible",
    "ph3": "90-130 word English description of the opening still as one paragraph, following the IMAGE PROMPT RULES",
    "ideogram": "a JSON OBJECT (not text) with high_level_description, style_description and compositional_deconstruction, exactly as the IMAGE PROMPT RULES show",
}
IMGRULES = {
    "qwen": """IMAGE PROMPT RULES: for every visible person write their clothes exactly as given in the beat's "wardrobe" (same
garments, same colours), never different ones.""",
    "ph3": """IMAGE PROMPT RULES (the "image_prompt" goes to the P-H3 image model, composed for @ORIENT@):
- Open with ONE sentence naming what the picture is and its medium, matching the film's STYLE (for example "A hand-drawn 2D
  ink-wash frame of ..." or "A watercolor illustration of ..." for animation, or "A candid 35mm photograph of ..." for
  live-action; never call an animated film a photograph) with the shot size and viewpoint. Then ONE scene: the people
  caught in a natural, mid-breath moment (never a stiff posed look), a few concrete objects, and the light with its source
  and direction (for example "low golden sunlight from the left").
- Describe the final picture as it looks, never as an editing command. Stop once the picture is fully described.
- Use each person's exact cast name. The app links each name to their reference photo, so do NOT describe faces or
  features that the photo already shows. Do describe hair only if the story changes it, clothes (from the beat's
  wardrobe), pose, gesture, facing direction, expression and where the eyes look.
- Describe the place with specific details. Show emotion only through posture, expression and distance.
- @HYPE@
- No text, logos or watermark in the picture unless the story needs it; then give the exact short words in quotes
  and where they sit.
- Keep it under 130 words: very long prompts make the picture worse.""",
    "ideogram": """IMAGE PROMPT RULES (the "image_prompt" goes to the Ideogram image model, composed for @ORIENT@).
Write it as a JSON OBJECT, not as text, in exactly this shape:
{
  "high_level_description": "one or two sentences: who is where, doing what, and the camera view",
  "style_description": {"aesthetics": "the look in a few words", "lighting": "source, direction and quality of the light",
                        "photo": "camera and lens, for example 35mm lens, shallow depth of field",
                        "medium": "photograph", "color_palette": ["#RRGGBB", "up to 6 colours"]},
  "compositional_deconstruction": {
    "background": "the place around and behind the people: walls, furniture, windows, time of day",
    "elements": [
      {"type": "obj", "desc": "one person or one important object"},
      {"type": "text", "text": "exact words that must be readable", "desc": "where the lettering is and how it looks"}
    ]
  }
}
- This model has no reference photos and does not know names. NEVER write a character's name inside the JSON.
  Give each visible person their own "obj" element and describe them fully: age and gender, build, face shape, skin
  tone, hair, facial hair, clothes (from the beat's wardrobe), pose, hands, facing direction, expression and where the
  eyes look. Copy the cast "look" notes word for word every time that person appears, so they look the same in every scene.
- 3 to 7 elements, the most important first: the people, then the objects that matter. Keep each "desc" under 45 words.
- The model sees no previous image, so every prompt stands alone: describe the place in full every time with the same details.
- "style_description" follows the STYLE OF THE FILM and stays the same in every scene (same lens, same palette).
  Use "photo" for a live-action look; for an illustration use "art_style" instead of "photo", never both.
- Add a "text" element ONLY when words must be readable in the picture (a sign, a screen); otherwise leave text out.
- @BOXES@
- @HYPE@""",
}



def cast_text(proj):
    people, places = [], []
    for r in proj.get("refs", []):
        if r.get("kind") == "group":
            continue  # a group photo only helps the picture models, the writer knows each person already
        if r.get("kind") == "place":
            places.append(r["name"])
        else:
            outs = sorted({str(b.get("outfit") or "any") for b in r.get("bodies") or []})
            people.append(f"- {r['name']} ({r.get('who') or 'character'}), photo as {r.get('age') or 'adult'}"
                          + (f": {r['look']}" if r.get("look") else "")
                          + (f". Has full-length photos for outfit {', '.join(outs)}: the picture models copy the clothes "
                             f"from them, so never invent different clothes or leave out a garment" if outs else ""))
    out = "\n".join(people) or "(no photos given - take the names from the story)"
    if places:
        out += "\nPLACES with a reference photo (use these exact names as the location when it fits): " + ", ".join(places)
    return out


def dialogue_to_text(items):
    out = []
    for d in items or []:
        if not isinstance(d, dict) or not str(d.get("line", "")).strip():
            continue
        delivery = re.sub(r"[()]", "", str(d.get("delivery", ""))).strip()
        speaker = re.sub(r"[():]", "", str(d.get("speaker", ""))).strip() or "Voice"
        line = " ".join(str(d["line"]).split())
        out.append(f"{speaker} ({delivery}): {line}" if delivery else f"{speaker}: {line}")
    return "\n".join(out)


CHUNK = {"gemini": 20, "openai": 14, "ollama": 12}


COSTUME = """You are the costume designer of the film "@TITLE@". Decide what each lead wears, ONCE, for the whole film.

THE STORY:
@STORY@

EXTRA NOTES: @NOTES@
VISUAL STYLE: @STYLE@

LEADS (use exactly these names):
@PEOPLE@

For each lead give 1 to 3 outfits, lettered A, B, C. Outfit A is what they wear from the start. Add a second outfit ONLY when the
story gives a reason: a time jump, a different day, a ceremony, work versus home, being out in the rain, a change the story names.
People wear the same clothes for the whole of one day. Write each outfit as plain English a picture model can draw: garment,
colour, fabric, one or two details, and the hair if it is styled. Fit the era, place and the person's age and means.
Return JSON: {"costumes": {"Name": {"A": "outfit", "B": "outfit"}}, "note": "one short sentence"}"""

ASSIGN = """Film "@TITLE@". Below are the beats in order and the COSTUME LIST. For every beat say which outfit each visible character wears.

COSTUME LIST:
@COSTUMES@

RULES: people keep the same outfit from beat to beat. Change a person's outfit only where the story gives a reason (a time jump,
a new day, a named change of clothes, an event). When unsure, keep the previous outfit. Use only the letters in the list.

BEATS:
@BEATS@

Return JSON: {"beats": [{"n": 1, "outfits": {"Name": "A"}}]}"""


def people_names(proj):
    """The leads that have a photo in the cast, once each."""
    out, seen = [], set()
    for r in proj.get("refs", []):
        if r.get("kind") in ("place", "group"):
            continue
        key = re.sub(r"\(.*?\)", "", r["name"]).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(re.sub(r"\(.*?\)", "", r["name"]).strip())
    return out


def base_name(name):
    return re.sub(r"\(.*?\)", "", str(name)).strip().lower()


def costumes_to_text(costumes):
    lines = []
    for who, outs in (costumes or {}).items():
        lines.append(who)
        lines += [f"{k}: {v}" for k, v in outs.items()]
        lines.append("")
    return "\n".join(lines).strip()


def parse_costumes(text):
    """'Maya' header lines followed by 'A: outfit' lines -> {"Maya": {"A": "outfit"}}."""
    out, who = {}, None
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z0-9]{1,3})\s*[:.)\-]\s*(.+)$", line)
        if m and who:
            out[who][m.group(1).upper()] = " ".join(m.group(2).split())
        elif not m:
            who = line.rstrip(":").strip()
            out.setdefault(who, {})
    return {k: v for k, v in out.items() if v}


def costume_block(proj):
    c = proj.get("costumes") or {}
    if not proj.get("use_costumes", True):
        return ("\nCLOTHES COME FROM THE PHOTOS: the cast's reference photos show what each person wears. Do NOT invent or "
                "describe clothes anywhere: leave every beat's \"wardrobe\" and \"outfits\" empty and write no garments in "
                "the action or the image prompt.\n")
    if not c:
        return ""
    return ("\nCOSTUME LIST (decided for the whole film; each beat names the outfit letter every visible person wears, "
            "and the clothes themselves are then taken from this list word for word):\n" + costumes_to_text(c) + "\n")


def compose_wardrobe(costumes, outfits):
    """'Maya: blue denim jacket; Raj: grey t-shirt' from {"Maya": "A", "Raj": "A"}, in the list's own words."""
    parts = []
    index = {base_name(k): v for k, v in (costumes or {}).items()}
    for who, letter in (outfits or {}).items():
        outs = index.get(base_name(who))
        txt = outs.get(str(letter).strip().upper()) if outs else None
        if txt:
            parts.append(f"{re.sub(r'[(].*?[)]', '', str(who)).strip()}: {txt.rstrip('. ')}")
    return "; ".join(parts)


def clean_outfits(costumes, outfits):
    """Keep only outfits that exist in the list, keyed by the list's own spelling of the name."""
    index = {base_name(k): (k, v) for k, v in (costumes or {}).items()}
    out = {}
    for who, letter in (outfits or {}).items() if isinstance(outfits, dict) else []:
        hit = index.get(base_name(who))
        L = str(letter).strip().upper()
        if hit and L in hit[1]:
            out[hit[0]] = L
    return out


def costume_plan(llm, proj, notify=None, cancelled=None):
    """The writer decides each lead's outfits once. Returns {"Name": {"A": "..."}} (empty if it cannot)."""
    people = people_names(proj)
    if not people:
        return {}
    ppl = "\n".join(f"- {r['name']} ({r.get('who') or 'character'}), age in photo: {r.get('age') or 'adult'}"
                    + (f"; look: {r['look']}" if r.get("look") else "")
                    for r in proj["refs"] if r.get("kind") not in ("place", "group"))
    user = fill(COSTUME, TITLE=proj.get("title") or proj.get("name", ""), STORY=proj["theme"], NOTES=proj.get("notes") or "none",
                STYLE=(proj.get("style_pref") or proj.get("style_bible") or "").strip() or "you choose what suits the story",
                PEOPLE=ppl)
    d = chat_json(llm, SYSTEM, user, "costumes", notify, cancelled)
    raw = d.get("costumes") if isinstance(d.get("costumes"), dict) else {}
    out = {}
    for name in people:
        hit = next((v for k, v in raw.items() if base_name(k) == base_name(name) and isinstance(v, dict)), None)
        if hit:
            cl = {str(a).strip().upper()[:3]: " ".join(str(b).split()) for a, b in hit.items() if str(b).strip()}
            if cl:
                out[name] = cl
    return out


def assign_outfits(llm, proj, indexes, notify=None, cancelled=None):
    """Which outfit each visible person wears in the given beats. Returns {index: {"Name": "A"}}."""
    beats = proj["beats"]
    text = "\n".join(f"{k + 1}. {beats[k]['title']}: {beats[k]['summary']} (people: "
                     f"{', '.join(map(str, beats[k].get('characters', [])))}; place: {beats[k].get('location', '')}; "
                     f"was wearing: {beats[k].get('wardrobe', '') or 'unknown'})" for k in indexes)
    user = fill(ASSIGN, TITLE=proj.get("title") or proj.get("name", ""), COSTUMES=costumes_to_text(proj.get("costumes")), BEATS=text)
    d = chat_json(llm, SYSTEM, user, "beats", notify, cancelled)
    out = {}
    for x in d.get("beats", []):
        try:
            k = int(x.get("n")) - 1
        except (TypeError, ValueError, AttributeError):
            continue
        if k in indexes:
            out[k] = clean_outfits(proj.get("costumes"), x.get("outfits"))
    return out


def _runtime(narrative, expand=False, target_n=0, **kw):
    if narrative:
        if expand and target_n:
            return fill(NARRATIVE_EXPAND_RUNTIME, TARGET_N=target_n), NARRATIVE_FIT
        return NARRATIVE_RUNTIME, NARRATIVE_FIT
    return fill(TIMER_RUNTIME, **kw), fill(TIMER_FIT, **kw)


def _beat_list(items):
    return [x for x in items if isinstance(x, dict)]


def outline(llm, proj, notify=None, cancelled=None):
    """Plan the beats.

    Narrative mode (proj["auto_length"]): the writer decides how many beats the story needs. When expanding a short
    idea (and/or using a developed treatment), it aims for a full multi-act cinematic arc rather than a rushed summary.
    Timer mode: follows the requested runtime, inventing rich scenes/moments when expanding.
    """
    clip = max(3, int(proj["clip_seconds"]))
    narrative = bool(proj.get("auto_length"))
    expand = should_expand(proj)
    sys_prompt = SYSTEM_EXPAND if expand else SYSTEM
    treatment_txt = treatment_to_text(proj.get("treatment"))
    treat_block = (f"FILM TREATMENT (follow its emotional arc, visual motifs, sound arc, character voices and sequences):\n"
                   f"{treatment_txt}\n") if treatment_txt else ""
    target_n, _ = _target_beats_for_treatment(proj)
    size = CHUNK.get(llm.get("writer"), 12)
    style_val = (proj.get("style_pref") or (proj.get("treatment") or {}).get("style_bible") or "").strip() \
        or "none given - you choose what suits this story"
    base = dict(STORY=proj["theme"], TREATMENT=treat_block, NOTES=proj.get("notes") or "none",
                STYLE=style_val, CAST=cast_text(proj), BEATRULES=BEATRULES, COSTUMES=costume_block(proj))
    if narrative:
        beats, head, rounds = [], {}, 0
        while rounds < 15:
            if cancelled and cancelled():
                break
            rounds += 1
            a = len(beats) + 1
            runtime, fit = _runtime(True, expand=expand, target_n=target_n)
            if a == 1:
                goal = (f"Aim for roughly {target_n} rich, well-paced beats across all acts. " if expand else "")
                part = (f"{goal}Write the beats of the story in order. If it needs more than {size} beats, write the "
                        f'first {size} and set "done": false; the next call will continue. Set "done": true only when '
                        "the last beat is the film's lingering closing image.")
            else:
                done = "\n".join(f"{k + 1}. {x.get('title', '')}: {x.get('summary', '')}" + (f" [outfits {x['outfits']}]" if x.get("outfits") else "") for k, x in enumerate(beats))
                part = (f"The beats planned so far:\n{done}\n\nContinue straight after beat {a - 1}: write the next beats "
                        f"(up to {size}), numbered from {a}. Do not repeat anything. Follow the treatment/story through its "
                        f'remaining acts. Set "done": true only when your last beat is the lingering closing image of the film, '
                        'otherwise false. Return only {"done": ..., "beats": [...]}.')
            if notify:
                notify("Reading the story and finding its beats..." if a == 1 else f"Finding the next beats (after {a - 1})...")
            user = fill(OUTLINE, RUNTIME=runtime, FIT=fit, PART=part, **base)
            try:
                d = chat_json(llm, sys_prompt, user, "beats", notify, cancelled)
            except Truncated:
                if size <= 3:
                    raise
                size = max(3, size // 2)  # the reply was cut off: ask for fewer beats per call
                rounds -= 1
                if notify:
                    notify(f"The reply was too long. Asking for {size} beats at a time...")
                continue
            got = _beat_list(d.get("beats", []))
            if a == 1:
                tr = proj.get("treatment") or {}
                head = {k: (d.get(k) or tr.get(k) or "") for k in ("title", "logline", "style_bible")}
            if not got:
                break
            beats += got
            if d.get("done") in (True, "true", "True") or len(got) < size and d.get("done") is not False:
                break
        head["beats"] = beats
        return split_long_speech(llm, head, notify, cancelled)
    total = max(2, round(proj["duration_sec"] / clip))
    vals = dict(MIN=round(proj["duration_sec"] / 60, 1), CLIP=clip)
    if total <= size + 3:
        runtime, fit = _runtime(False, N=total, LO=max(2, round(total * 0.8)), HI=max(3, round(total * 1.2)), **vals)
        try:
            d = chat_json(llm, sys_prompt, fill(OUTLINE, RUNTIME=runtime, FIT=fit, PART="", **base), "beats", notify, cancelled)
            tr = proj.get("treatment") or {}
            for k in ("title", "logline", "style_bible"):
                if not d.get(k) and tr.get(k):
                    d[k] = tr[k]
            return split_long_speech(llm, d, notify, cancelled)
        except Truncated:
            if size <= 3:
                raise
            size = max(3, size // 2)  # cut off: plan it in smaller chunks below
            if notify:
                notify(f"The reply was too long. Planning {size} beats at a time...")
    head, beats, tries = {}, [], 0
    while len(beats) < total and tries < total:
        if cancelled and cancelled():
            break
        a = len(beats) + 1
        m = min(size, total - len(beats))
        if total - len(beats) - m < size // 3:  # do not leave a tiny last chunk
            m = total - len(beats)
        b = a + m - 1
        if notify:
            notify(f"Planning beats {a}-{b} of about {total}...")
        done = "\n".join(f"{k + 1}. {x.get('title', '')}: {x.get('summary', '')}" + (f" [outfits {x['outfits']}]" if x.get("outfits") else "") for k, x in enumerate(beats)) or "(none yet)"
        part = (f"THE FILM HAS {total} BEATS IN ALL. THIS CALL: write ONLY beats {a} to {b} ({m} beats), numbered in order.\n"
                f"The story runs from the start (0%) to its ending (100%). Beats {a}-{b} cover roughly "
                f"{round((a - 1) / total * 100)}% to {round(b / total * 100)}% of it, so pace the story to land there. "
                + ("Beat 1 is the opening. " if a == 1 else f"Continue straight after the beats already planned:\n{done}\n")
                + (f"Beat {total} must be the lingering closing image of the film. " if b >= total else
                   "Do not wrap the story up yet: it carries on after these beats. ")
                + ("" if a == 1 else 'Return only {"beats": [...]} with the same fields (no title / logline / style_bible).'))
        runtime, fit = _runtime(False, N=m, LO=m, HI=m, **vals)
        try:
            d = chat_json(llm, sys_prompt, fill(OUTLINE, RUNTIME=runtime, FIT=fit, PART=part, **base), "beats", notify, cancelled)
        except Truncated:
            if size <= 3:
                raise
            size = max(3, size // 2)
            continue
        got = _beat_list(d.get("beats", []))
        if a == 1:
            tr = proj.get("treatment") or {}
            head = {k: (d.get(k) or tr.get(k) or "") for k in ("title", "logline", "style_bible")}
        if not got:
            tries += 1
            continue
        beats += got[:m]
    head["beats"] = beats
    return split_long_speech(llm, head, notify, cancelled)


SPLIT = """These beats of the film "@TITLE@" have too much speech for ONE video clip (a clip carries at most @CAP@ seconds of
speech: 2 to 3 short sentences, about 20 words).

For each beat below, replace it with 2 or 3 beats that together cover the same moment and the same lines, so that every new
beat holds no more than @CAP@ seconds of speech. Change the picture between them: Beat N: the speaker (close-up or
medium); Beat N+1: the other person reacts or answers (reverse shot); and, when it helps, a cutaway to a detail or a
reaction. In each "summary" say exactly which lines are spoken in that beat. Keep the same fields, place, wardrobe and
characters as the original beat.

THE BEATS TO REPLACE:
@BEATS@

Return JSON: {"replacements": [{"index": <the number of the original beat>, "beats": [ <beats with the same fields as the
original, plus "speech_seconds"> ]}]}"""


def _secs(b):
    try:
        return float(str(b.get("speech_seconds", 0)).split()[0].replace("s", "") or 0)
    except (ValueError, IndexError):
        return 0.0


def split_long_speech(llm, d, notify=None, cancelled=None):
    """Ask the writer to split beats whose speech is more than a clip can carry. Keeps the plan if that fails."""
    beats = _beat_list(d.get("beats", []))
    long_ = [k for k, b in enumerate(beats) if _secs(b) > SPEECH_CAP]
    if not long_:
        return d
    if notify:
        notify(f"Splitting {len(long_)} beat(s) with too much dialogue for one clip...")
    try:
        text = json.dumps([{"index": k + 1, **beats[k]} for k in long_], ensure_ascii=False, indent=1)
        r = chat_json(llm, SYSTEM, fill(SPLIT, TITLE=d.get("title", ""), CAP=SPEECH_CAP, BEATS=text),
                      "replacements", notify, cancelled)
        rep = {}
        for item in r["replacements"]:
            try:
                k = int(item.get("index")) - 1
            except (TypeError, ValueError, AttributeError):
                continue
            new = _beat_list(item.get("beats", []))
            if k in long_ and len(new) >= 2:
                for x in new:  # a split beat is a new angle on the same moment: it never "continues" a last frame
                    x.setdefault("link", "new_shot")
                rep[k] = new
        out = []
        for k, b in enumerate(beats):
            out += rep.get(k, [b])
        d = {**d, "beats": out}
    except Exception:  # noqa: keep the original plan if the split step fails
        if cancelled and cancelled():
            raise
    return d


STAGING = """You are the director and cinematographer of the film "@TITLE@". Plan the staging of the scenes below so that the shots cut
together: the room stays the same and people stay on the same side of the frame.

LOOK OF THE FILM: @STYLE@
LEADS: @PEOPLE@

For EACH scene give:
1. "set": the fixed layout of the place in one sentence, from the camera's main viewpoint: which wall has the door, the window,
   the main furniture, the big objects, and where they are (left, right, back, centre). Only things that never move. Skip this
   (write "") for a place whose SET IS ALREADY DECIDED below.
2. "blocking": where each person stands at the start of the scene: "side" (left | centre | right of the frame), "depth"
   (foreground | midground | background), "facing" (left | right | camera | away) and "pose" (a few words: sitting on the sofa).
3. For every beat: "shot_size", "angle", "move" (camera movement) and "shot_type", and "changes" ONLY when the story makes someone move (then give that person's new
   side, depth, facing and pose; it stays like that for the rest of the scene).

RULES (the 180-degree rule):
- Two people who talk face each other: one is on the left of the frame facing right, the other on the right facing left. They
  keep those sides in EVERY shot of the scene, also in singles and close-ups. A single of the person on the left shows them on
  the left of the frame looking right. Never flip them.
- People move only when the story says so (someone stands up, walks to the door). Then use "changes".
- Shot sizes (use exactly these words): establishing wide | wide | medium | medium close-up | close-up | over-the-shoulder | insert.
  The first beat of a scene is an establishing wide or wide. Never three beats in a row with the same size. In a conversation
  go wide or medium, then singles or over-the-shoulder for each speaker, and close-up on the emotional peak. Use an insert for
  the key object. Do not use close-ups everywhere.
- Angles: "eye level" unless a power shift or a feeling needs "low angle" or "high angle".
- Camera movement ("move", exactly one of: static | push in | pull out | pan left | pan right | tilt up | tilt down | tracking |
  handheld | crane up | orbit): "static" for grounded dialogue, a slow "push in" toward an emotional shift, "tracking" when a person
  walks, "handheld" for tension or intimacy. Mix still frames with subtle motivated movement so the film feels alive.
- Shot type ("shot_type", exactly one of: single | two-shot | group | over-the-shoulder | point of view | insert): how many
  people are in the frame and how it is framed.

SCENES (numbered; "beats" are the global beat numbers):
@SCENES@

Return JSON:
{"scenes": [{"scene": 1, "set": "...", "blocking": {"Name": {"side": "left", "depth": "midground", "facing": "right", "pose": "..."}},
  "beats": [{"n": 1, "shot_size": "wide", "angle": "eye level", "move": "static", "shot_type": "two-shot", "changes": {}}]}]}"""


def staging_plan(llm, proj, scene_numbers, notify=None, cancelled=None):
    """The writer plans sets, positions and shot sizes for the given scene numbers (1-based). Returns {scene_no: {...}}."""
    beats = proj["beats"]
    groups = staging.scenes(beats)
    sets = proj.get("sets") or {}
    blocks = []
    for sn in scene_numbers:
        g = groups[sn - 1]
        key = staging.loc_key(beats[g[0]].get("location"))
        lines = [f"Scene {sn}: {beats[g[0]].get('location', '')}; people: {', '.join(staging.people_of(beats, g)) or 'none'}"]
        if key in sets:
            lines.append(f"  SET IS ALREADY DECIDED: {sets[key]}")
        for i in g:
            lines.append(f"  beat {i + 1}: {beats[i].get('title', '')}: {beats[i].get('summary', '')[:220]}"
                         f" (visible: {', '.join(map(staging.shown, beats[i].get('characters', []))) or 'nobody'})")
        blocks.append("\n".join(lines))
    people = "; ".join(f"{r['name']}" + (f" ({r['look']})" if r.get("look") else "")
                       for r in proj["refs"] if r.get("kind") not in ("place", "group")) or "see the beats"
    user = fill(STAGING, TITLE=proj.get("title") or proj["name"], STYLE=proj.get("style_bible") or proj.get("style_pref") or "natural",
                PEOPLE=people, SCENES="\n\n".join(blocks))
    d = chat_json(llm, SYSTEM, user, "scenes", notify, cancelled)
    out = {}
    for x in d["scenes"]:
        try:
            out[int(x.get("scene"))] = x
        except (TypeError, ValueError, AttributeError):
            pass
    return {k: v for k, v in out.items() if k in scene_numbers}


DIRECTOR = """You are the director of photography of the film "@TITLE@". The scenes are now fully written. Read each shot below
(what happens, who speaks, where people stand) together with the shots before and after it, and choose the camera that does
the most for THAT moment.

LOOK OF THE FILM: @STYLE@

For every shot give:
- "shot_size": exactly one of: establishing wide | wide | medium | medium close-up | close-up | over-the-shoulder | insert
- "angle": eye level | low angle | high angle (eye level unless power or feeling needs more)
- "shot_type": exactly one of: single | two-shot | group | over-the-shoulder | point of view | insert
- "move": exactly one of: static | push in | pull out | pan left | pan right | tilt up | tilt down | tracking | handheld | crane up | orbit
- "seconds": the clip length in seconds (3 to 20), or null to keep the film's default. Never shorter than the dialogue needs
  ("min_seconds"). Give a quiet look or a pause a little more time; a quick reaction less.
- "camera": one short plain sentence for the video prompt that describes exactly the size and move you chose (for example
  "Slow push in on her face." or "Locked-off camera, no movement."). It must never contradict "move". If a shot has
  "camera_by_hand", the person wrote that text: set "camera" to null and choose a "move" that agrees with it.
- "why": one short sentence saying why this camera suits the shot.

RULES:
- Choose from what is written: a confession gets a slow push in on the speaker, an argument cuts between singles, a walk gets
  tracking, a key object gets an insert, a new place opens on an establishing wide.
- Keep the 180-degree rule: people stay on the sides of the frame given in "staging".
- Vary the sizes: never three shots in a row with the same size. Mix calm static frames with subtle motivated moves
  (gentle push-in, slight tracking, soft pan) so the edit feels alive rather than frozen.
- A shot with two people talking to each other is a two-shot, over-the-shoulder or a single, never a close-up of nobody.

SHOTS BEFORE AND AFTER THIS GROUP (already decided or still to come, for context only):
@CONTEXT@

SHOTS TO DECIDE:
@SHOTS@

Return JSON:
{"shots": [{"n": 1, "shot_size": "wide", "angle": "eye level", "shot_type": "two-shot", "move": "static", "seconds": null, "camera": "Locked-off wide shot, no movement.", "why": "..."}]}"""


def _speech_min_seconds(b):
    import h3
    words = sum(len(w.split()) for _, _, w in h3.parse_dialogue(b.get("dialogue", "")))
    return max(3, -(-words // 2)) if words else 3  # about 2 words a second, as the dialogue limit


def _shot_line(proj, i, full):
    b = proj["beats"][i]
    d = {"n": i + 1, "title": b.get("title", ""), "location": b.get("location", ""),
         "people": [staging.shown(c) for c in b.get("characters", [])],
         "now": {"shot_size": b.get("shot_size", ""), "angle": b.get("angle", ""), "shot_type": b.get("shot_type", ""),
                 "move": b.get("move", "")}}
    if full:
        d.update({"happens": (b.get("action") or b.get("summary") or "")[:400], "dialogue": (b.get("dialogue") or "")[:400],
                  "staging": staging.text(proj, b)[:300] if b.get("blocking") else "",
                  **({"camera_by_hand": b["camera"]} if b.get("camera_hand") and b.get("camera") else
                     ({"camera_now": b["camera"]} if b.get("camera") else {})),
                  "default_seconds": beat_seconds(proj, b), "min_seconds": _speech_min_seconds(b)})
    else:
        d["happens"] = (b.get("summary") or b.get("action") or "")[:160]
    return json.dumps(d, ensure_ascii=False)


def director_pass(llm, proj, indexes, notify=None, cancelled=None):
    """The writer reads the written shots (and the neighbours) and picks the camera for the beats in `indexes`.
    Returns {beat_number: {...}}. Beats outside `indexes` are shown for context only."""
    n = len(proj["beats"])
    around = [k for k in (indexes[0] - 2, indexes[0] - 1, indexes[-1] + 1, indexes[-1] + 2) if 0 <= k < n and k not in indexes]
    context = "\n".join("- " + _shot_line(proj, k, False) for k in around) or "(none)"
    shots = "\n".join(_shot_line(proj, i, True) for i in indexes)
    user = fill(DIRECTOR, TITLE=proj.get("title") or proj["name"],
                STYLE=proj.get("style_bible") or proj.get("style_pref") or "natural", CONTEXT=context, SHOTS=shots)
    d = chat_json(llm, SYSTEM, user, "shots", notify, cancelled)
    out = {}
    for x in d["shots"]:
        try:
            k = int(x.get("n"))
        except (TypeError, ValueError, AttributeError):
            continue
        if k - 1 in indexes:
            out[k] = x
            lo = _speech_min_seconds(proj["beats"][k - 1])
            try:
                if x.get("seconds") is not None and int(float(x["seconds"])) < lo:
                    x["seconds"] = lo  # never cut the dialogue short
            except (TypeError, ValueError):
                x["seconds"] = None
    return out


def translate_lines(llm, proj, lines, language, notify=None, cancelled=None):
    """Translate spoken lines (a list of strings) into `language`. Returns a list of the same length."""
    out = []
    for k in range(0, len(lines), 30):
        part = lines[k:k + 30]
        if notify:
            notify(f"Translating subtitles into {language} ({min(len(lines), k + 30)}/{len(lines)})")
        user = (f'Translate each numbered line of film dialogue from {proj.get("language") or "English"} into natural, short '
                f'{language} subtitles. Keep names. One output line per input line, same order, no notes.\n\n'
                + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(part))
                + '\n\nReturn JSON: {"lines": ["...", "..."]}')
        got = None
        for _ in range(2):
            d = chat_json(llm, SYSTEM, user, "lines", notify, cancelled)
            if isinstance(d["lines"], list) and len(d["lines"]) == len(part):
                got = [str(x).strip() for x in d["lines"]]
                break
        if got is None:
            raise RuntimeError("The writer returned the wrong number of translated lines. Try again.")
        out += got
    return out


CONTINUITY = """You are the script supervisor of the film "@TITLE@". Read the shots of each scene below, in order, and find
CONTINUITY MISTAKES a viewer would notice when the shots are cut together: a person's clothes or hair that change without a
reason, a prop that appears, disappears or changes hands, light or time of day that jumps, weather, a person on the wrong
side of the frame or looking the wrong way for the dialogue, someone in a shot who has left, a wrong age.

LOOK OF THE FILM: @STYLE@

Only report a real problem that you can point to in the text. Do not invent problems and do not comment on style. If a scene
has no problems, report nothing for it. For each problem give the beat numbers involved, a short "kind" (wardrobe | prop |
light | time | position | eyeline | person | other), "problem" (one sentence) and "fix" (one concrete change to the text of one
named beat).

SCENES (each line is one beat):
@SCENES@

Return JSON: {"issues": [{"beats": [2, 3], "kind": "wardrobe", "problem": "...", "fix": "..."}]}. Use {"issues": []} when all is well."""


def continuity_check(llm, proj, notify=None, cancelled=None, per_call=4):
    """Read the written scenes like a script supervisor. Returns a list of {beats, kind, problem, fix}."""
    beats = proj["beats"]
    groups = staging.scenes(beats)
    issues = []
    for k in range(0, len(groups), per_call):
        if cancelled and cancelled():
            raise RuntimeError("Cancelled")
        chunk = groups[k:k + per_call]
        if notify:
            notify(f"Checking continuity, scenes {k + 1}-{k + len(chunk)} of {len(groups)}")
        blocks = []
        for gi, g in enumerate(chunk, k + 1):
            lines = [f"Scene {gi}: {beats[g[0]].get('location', '')}"]
            for i in g:
                b = beats[i]
                lines.append("  " + json.dumps({"beat": i + 1, "people": [staging.shown(c) for c in b.get("characters", [])],
                                                "ages": b.get("ages", {}), "wardrobe": (b.get("wardrobe") or "")[:260],
                                                "happens": (b.get("action") or b.get("summary") or "")[:360],
                                                "dialogue": (b.get("dialogue") or "")[:240],
                                                "staging": staging.text(proj, b)[:240] if b.get("blocking") else "",
                                                "sound": (b.get("sound") or "")[:120]}, ensure_ascii=False))
            blocks.append("\n".join(lines))
        user = fill(CONTINUITY, TITLE=proj.get("title") or proj["name"],
                    STYLE=proj.get("style_bible") or proj.get("style_pref") or "natural", SCENES="\n\n".join(blocks))
        text = chat(llm, SYSTEM, user, notify=notify, cancelled=cancelled)
        try:
            d = parse_json(text)
        except Exception:  # noqa: one retry with the strict reminder
            d = parse_json(chat(llm, SYSTEM, user + "\n\nIMPORTANT: reply with ONE complete, valid JSON object only.",
                                notify=notify, cancelled=cancelled))
        for x in d.get("issues") or []:
            try:
                nums = sorted({int(n) for n in x.get("beats", []) if 1 <= int(n) <= len(beats)})
            except (TypeError, ValueError):
                continue
            if nums and str(x.get("problem", "")).strip():
                issues.append({"beats": nums, "ids": [beats[n - 1]["id"] for n in nums],
                               "kind": str(x.get("kind", "other"))[:20].lower(),
                               "problem": str(x["problem"]).strip()[:300], "fix": str(x.get("fix", "")).strip()[:300]})
    return issues


BRIDGE = """You are the script supervisor and editor of the film "@TITLE@". A continuity problem was found in the cut:

PROBLEM: @PROBLEM@
SUGGESTED FIX: @FIX@

Plan ONE short new shot to insert between the BEFORE shot and the AFTER shot, so that the cut makes sense and the problem is gone.

BEFORE (the shot it follows): @BEFORE@
AFTER (the shot that comes next): @AFTER@
OUTFITS (letters you may use per person): @OUTFITS@

RULES:
- The new shot is a short visual bridge of 3 to 6 seconds. Do not change the story: no new plot, no new events that change the
  ending. Show only what the fix needs (a person walking into a room, a door, a glance, a cutaway to an object).
- Use only people who appear in BEFORE or AFTER. Say in "outfits" which outfit letter each person wears IN THIS SHOT (the one
  that makes the cut work). Leave "outfits" empty if there is no outfit list.
- Usually no dialogue. "location" is where this shot happens (the same place as BEFORE unless the fix needs another).
- Write in English. "summary" is one or two plain sentences of what we SEE.

Return JSON: {"shot": {"title": "...", "summary": "...", "characters": ["Name"], "outfits": {"Name": "A"}, "location": "..."}}"""


def _bridge_line(b):
    return json.dumps({"title": b.get("title", ""), "place": b.get("location", ""),
                       "people": [staging.shown(c) for c in b.get("characters", [])], "outfits": b.get("outfits") or {},
                       "wardrobe": (b.get("wardrobe") or "")[:240], "happens": (b.get("action") or b.get("summary") or "")[:340],
                       "dialogue": (b.get("dialogue") or "")[:160]}, ensure_ascii=False)


def bridge_plan(llm, proj, after_index, issue, notify=None, cancelled=None):
    """Plan ONE short shot to insert after beat `after_index` (0-based) to fix a continuity issue. Returns the writer's dict."""
    beats = proj["beats"]
    before = beats[after_index]
    after = beats[after_index + 1] if after_index + 1 < len(beats) else before
    outfits = "; ".join(f"{who}: " + ", ".join(f"{k} = {v}" for k, v in outs.items())
                        for who, outs in (proj.get("costumes") or {}).items()) or "(no outfit list)"
    user = fill(BRIDGE, TITLE=proj.get("title") or proj["name"], PROBLEM=issue.get("problem", ""), FIX=issue.get("fix", "") or "(none)",
                BEFORE=_bridge_line(before), AFTER=_bridge_line(after), OUTFITS=outfits)
    d = chat_json(llm, SYSTEM, user, "shot", notify, cancelled)
    shot = d["shot"]
    if not isinstance(shot, dict) or not str(shot.get("summary", "")).strip():
        raise RuntimeError("The writer did not plan a usable shot. Try again.")
    return shot


def staging_all(llm, proj, notify=None, cancelled=None, per_call=5):
    """Plan every scene in chunks and return the combined plan. Sets decided in earlier chunks are reused in later ones."""
    groups = staging.scenes(proj["beats"])
    plan, nums = {}, list(range(1, len(groups) + 1))
    for k in range(0, len(nums), per_call):
        if cancelled and cancelled():
            raise RuntimeError("Cancelled")
        part = nums[k:k + per_call]
        if notify:
            notify(f"Planning positions and shots for scenes {part[0]}-{part[-1]} of {len(nums)}")
        got = staging_plan(llm, proj, part, notify, cancelled)
        plan.update(got)
        staging.apply_plan(proj, got)  # fills proj["sets"] so the next chunk sees them
    return plan


def beat_seconds(proj, b):
    """Length of this scene's clip: the scene's own setting, otherwise the film's default."""
    try:
        v = int(float(b.get("seconds")))
        if 2 <= v <= 30:
            return v
    except (TypeError, ValueError):
        pass
    return int(proj["clip_seconds"])


def _beat_brief(proj, i):
    b = proj["beats"][i]
    return {"n": i + 1, "title": b["title"], "summary": b["summary"], "link": b.get("link", "new_shot"),
            "characters": b.get("characters", []), "ages": b.get("ages", {}), "location": b.get("location", ""),
            "wardrobe": b.get("wardrobe", ""), "scene_card": b.get("scene_card", {}),
            **({"staging": staging.text(proj, b)} if b.get("blocking") or b.get("shot_size") else {})}


def write_batch(llm, proj, indexes, notify=None, cancelled=None, extra_instruction=""):
    """Write (and review) the scripts for the given beat indexes. Returns {index: fields}."""
    beats = proj["beats"]
    clip = int(proj["clip_seconds"])
    words = max(6, round(min(clip, SPEECH_CAP) * 2))  # a clip carries at most 10 s of speech
    first = indexes[0]
    sys_prompt = system_for(proj)
    treatment_txt = treatment_to_text(proj.get("treatment"))
    treat_block = (f"FILM TREATMENT (stay faithful to its theme, character voices, motifs and sound arc):\n{treatment_txt}\n") \
        if treatment_txt else ""
    prev = "\n".join(
        f"Beat {k + 1} [{beats[k].get('title', '')}]: {beats[k].get('dialogue') or '(silent)'}\n"
        f"  emotion: {(beats[k].get('scene_card') or {}).get('emotion', '')} | ends: {beats[k].get('action', '')[-320:]}"
        for k in range(max(0, first - 3), first)) or "(this is the opening)"
    common = dict(TITLE=proj["title"], LOGLINE=proj["logline"], STYLE=proj["style_bible"], STORY=proj["theme"],
                  TREATMENT=treat_block, CAST=cast_text(proj), LANG=proj["language"], WORDS=words, CLIP=clip,
                  IMGSPEC=IMGSPEC.get(IMAGE_MODEL, IMGSPEC["qwen"]),
                  IMGRULES=img_rules(), EXTRA=extra_instruction.strip() or "(none)")
    user = fill(WRITE, OUTLINE="\n".join(f"{k + 1}. [{b.get('link')}] {b['title']}: {b['summary']}"
                                         for k, b in enumerate(beats)),
                PREV=prev, FIRST=first + 1, LAST=indexes[-1] + 1,
                BEATS=json.dumps([_beat_brief(proj, i) for i in indexes], ensure_ascii=False, indent=1), **common)

    def by_number(d):
        out = {}
        for pos, item in enumerate(x for x in d["beats"] if isinstance(x, dict)):
            try:
                n = int(item.get("n")) - 1
            except (TypeError, ValueError):
                n = indexes[pos] if pos < len(indexes) else -1
            if n in indexes:
                out[n] = item
        return out

    draft = by_number(chat_json(llm, sys_prompt, user, "beats", notify, cancelled))
    missing = [i + 1 for i in indexes if not str(draft.get(i, {}).get("action", "")).strip()]
    if missing:
        raise RuntimeError(f"The writer skipped scene(s) {missing}. Press 'Write missing scripts' to try again.")
    review_note = ""
    if llm.get("review", True):
        if notify:
            notify(f"Checking logic and {proj['language']} for scenes {first + 1}-{indexes[-1] + 1}...")
        packed = [{**_beat_brief(proj, i), **{k: v for k, v in draft[i].items() if k != "n"}} for i in indexes]
        try:
            checked = by_number(chat_json(llm, sys_prompt, fill(
                REVIEW, BEATS=json.dumps(packed, ensure_ascii=False, indent=1), **common),
                "beats", notify, cancelled))
            for i, item in checked.items():
                for k, v in item.items():
                    if k == "note" or (k == "dialogue" and isinstance(v, list)) or v:
                        draft[i][k] = v
        except Exception as e:  # keep the draft if only the check failed
            review_note = f"Automatic check did not run: {e}"
    result = {}
    for i in indexes:
        d = draft[i]
        text = dialogue_to_text(d.get("dialogue"))
        action = str(d.get("action", "")).strip()
        camera = str(d.get("camera", "")).strip()
        spoken = len(re.sub(r"(?m)^[^:\n]{1,40}:\s*", "", text).split())
        note = str(d.get("note", "") or review_note)
        if spoken > words * 1.4:
            note = (note + " " if note else "") + (
                f"Dialogue is about {round(spoken / 2)} s: too long for one clip. Split this scene in two.")
        result[i] = {
            "shot": str(d.get("shot", "")), "action": action, "camera": camera, "dialogue": text,
            "sound": str(d.get("sound", "")).strip(),
            "image_prompt": img_text(d.get("image_prompt", "")),
            "video_prompt": " ".join(x for x in (action, camera, text.replace("\n", " ")) if x),
            "review_note": note, "approved": False, "prompt_override": "",
        }
    return result


REIMG = """Rewrite ONLY the "image_prompt" of each beat of the film "@TITLE@". The rest of the beat stays as it is.

STYLE OF THE FILM: @STYLE@

CAST:
@CAST@

@IMGRULES@

BEATS:
@BEATS@

Return JSON: {"beats": [{"n": 1, "image_prompt": "@IMGSPEC@"}]}"""


def rewrite_images(llm, proj, indexes, notify=None, cancelled=None):
    """New image prompts, in the chosen image model's style, for existing scenes. Returns {index: prompt}."""
    beats = proj["beats"]
    text = []
    for k in indexes:
        b = beats[k]
        text.append(f"{k + 1}. [{b.get('link')}] shot: {b.get('shot', '')}; location: {b.get('location', '')}; "
                    f"people: {', '.join(map(str, b.get('characters', [])))}\n   scene: {b.get('action', '') or b.get('summary', '')}"
                    + (f"\n   current image prompt (keep its facts, change its style): {b['image_prompt']}" if b.get("image_prompt") else ""))
    user = fill(REIMG, TITLE=proj["title"], STYLE=proj["style_bible"], CAST=cast_text(proj), BEATS="\n".join(text),
                IMGSPEC=IMGSPEC.get(IMAGE_MODEL, IMGSPEC["qwen"]),
                IMGRULES=img_rules())
    d = chat_json(llm, SYSTEM, user, "beats", notify, cancelled)
    out = {}
    for x in d.get("beats", []):
        try:
            k = int(x.get("n")) - 1
        except (TypeError, ValueError):
            continue
        if k in indexes and img_text(x.get("image_prompt", "")):
            out[k] = img_text(x["image_prompt"])
    return out


LENGTH = """THE STORY:
@STORY@

EXTRA NOTES: @NOTES@

Decide how long this film should be so that it tells the story well without padding. Each scene is ONE video clip of
@CLIP@ seconds, and a scene is one continuous moment (one place, one action, a few lines of dialogue). Think about the
number of distinct moments, places and emotional turns in the story. Short, simple stories need 6 to 15 scenes; richer
ones 20 to 40; epics more. Return JSON: {"notes": ["one short sentence on why"], "scenes": <whole number>}"""


def suggest_length(llm, proj, notify=None, cancelled=None):
    """Let the writer pick the number of scenes. Returns an int."""
    clip = max(3, int(proj["clip_seconds"]))
    user = fill(LENGTH, STORY=proj["theme"], NOTES=proj.get("notes") or "none", CLIP=clip)
    d = chat_json(llm, SYSTEM, user, "notes", notify, cancelled)
    try:
        n = int(float(d.get("scenes")))
    except (TypeError, ValueError):
        n = 0
    return min(150, max(4, n)) if n else 0


SCORE = """You are the film composer's assistant. Plan the background score of the film "@TITLE@" and write ready-to-use
prompts for MiniMax Music for each cue.

STORY: @LOGLINE@
LOOK AND FEEL: @STYLE@
EXTRA NOTES: @NOTES@

THE SCENES IN ORDER (time is the start of the scene in the film; each scene is one clip of @CLIP@ seconds):
@SCENES@

HOW TO PLAN
- Group the scenes into CUES. A cue is a stretch of film with one mood, so a new cue starts at a change of place, time,
  emotion or tension. Aim for cues of about 20 to 60 seconds; a very short film may have 2 or 3, a long film many.
  Cues must cover scenes 1 to @LAST@ with no gaps and no overlaps, in order.
- One mood per cue. Never mix romantic, tense and joyful in one cue. Let the music support the feeling underneath the
  scene, not describe the action. Silence is allowed: a scene of quiet emotion may use "level": "none" or a single
  instrument. When people talk, the music stays soft and sparse so the voice can be heard.
- Give the film one musical identity: reuse a small set of instruments and one simple motif across cues, changing only
  the intensity, so that it sounds like one score. Choose instruments and style that suit this story, its place and its
  era (choose instruments that fit the story setting and period; do not force them).
- No vocals, no lyrics, no hype words (epic, stunning, cinematic masterpiece).

FIELDS FOR EACH CUE
- "music_prompt": ONE line in English for the style box: genre, mood, tempo in BPM, the instruments, the scene or vibe,
  and end it with "no vocals". Specific words, no contradictions. For example: "Minimal cinematic underscore, solo felt
  piano and soft sustained strings, 60 BPM, restrained and tense, no vocals, no drums, lots of silence between notes".
- "lyrics": the structure box. NO words to sing: only tags from [Intro] [Build Up] [Inst] [Break] [Outro], each with a
  short instruction in brackets, for example "[Intro] (single piano notes, very quiet) [Inst] (strings enter slowly, low)
  [Outro] (fade to silence)". Make the length of the structure fit the cue's length.
- "level": one of "none", "very soft", "soft", "medium", "full".
- "fade_in" and "fade_out": short words such as "from silence", "2 s", "hard cut", "cross into next cue".
- "why": one short sentence on the emotion this cue serves.

Return JSON: {"cues": [{"from": 1, "to": 4, "title": "", "mood": "", "music_prompt": "", "lyrics": "", "level": "soft",
"fade_in": "", "fade_out": "", "why": ""}]}"""


def score_plan(llm, proj, notify=None, cancelled=None):
    """The music plan: a list of cues (scene ranges) with MiniMax Music prompts."""
    clip = max(3, int(proj["clip_seconds"]))
    beats = proj["beats"]
    lines, t = [], 0
    for i, b in enumerate(beats):
        card = b.get("scene_card") or {}
        talk = b.get("dialogue")
        talk = dialogue_to_text(talk) if isinstance(talk, list) else (talk or "")
        lines.append(f"{i + 1}. [{t // 60}:{t % 60:02d}] {b.get('title', '')} | place: {b.get('location', '')} | "
                     f"{b.get('summary') or (b.get('action') or '')[:200]}"
                     + (f" | emotion: {card.get('emotion')}" if card.get("emotion") else "")
                     + (f" | people speak: {talk[:140]}" if talk.strip() else " | no speech"))
        t += beat_seconds(proj, b)
    user = fill(SCORE, TITLE=proj.get("title") or proj["name"], LOGLINE=proj.get("logline") or proj["theme"][:600],
                STYLE=proj.get("style_bible") or "none", NOTES=proj.get("notes") or "none", CLIP=clip,
                SCENES="\n".join(lines), LAST=len(beats))
    d = chat_json(llm, SYSTEM, user, "cues", notify, cancelled)
    cues, nxt = [], 1
    for c in d["cues"]:
        if not isinstance(c, dict):
            continue
        try:
            a, z = int(c.get("from")), int(c.get("to"))
        except (TypeError, ValueError):
            continue
        a = max(a, nxt)  # no overlaps, no gaps
        if a > len(beats):
            break
        z = min(max(z, a), len(beats))
        cues.append({"from": a, "to": z, "title": str(c.get("title", "")), "mood": str(c.get("mood", "")),
                     "music_prompt": str(c.get("music_prompt", "")), "lyrics": str(c.get("lyrics", "")),
                     "level": str(c.get("level", "soft")), "fade_in": str(c.get("fade_in", "")),
                     "fade_out": str(c.get("fade_out", "")), "why": str(c.get("why", ""))})
        nxt = z + 1
    if cues and nxt <= len(beats):
        cues[-1]["to"] = len(beats)
    return cues


# ---- keeping speech inside one clip -------------------------------------------------------------
SPEECH_WORDS = 22   # about 8-10 seconds of natural speech
SPEECH_LINES = 3


def speech_limits(seconds):
    """(words, lines) that fit a clip of this many seconds. The default 10 s clip keeps the usual 22 words, 3 lines."""
    return max(8, round(2.2 * seconds)), max(2, round(seconds / 3.3))


def split_speech(text, cap=SPEECH_WORDS, max_lines=SPEECH_LINES):
    """Cut dialogue text ("Name (delivery): line" per row) into chunks of whole lines that each fit one clip."""
    rows = [r.strip() for r in (text or "").splitlines() if r.strip()]
    chunks, cur, n = [], [], 0
    for r in rows:
        body = r.split(":", 1)[1] if ":" in r[:90] else r
        k = len(body.split())
        if cur and (n + k > cap or len(cur) >= max_lines):
            chunks.append("\n".join(cur))
            cur, n = [], 0
        cur.append(r)
        n += k
    if cur:
        chunks.append("\n".join(cur))
    return chunks


RESPLIT = """In the film "@TITLE@" one beat has more dialogue than a single video clip can carry, so it is being split into
@K@ beats. The lines are already divided. Write the picture for each new beat.

ORIGINAL BEAT
place: @LOCATION@
people: @PEOPLE@
wardrobe: @WARDROBE@
what happens: @ACTION@
scene card: @CARD@
original shot: @SHOT@

THE NEW BEATS AND THEIR LINES (the speaker of the lines speaks them to the camera-side partner, lips moving):
@CHUNKS@

RULES
- Change the picture from one beat to the next: the speaker in close-up or medium shot, then the reverse shot of the person who
  listens or answers, and now and then a cutaway to a detail (an object, a hand, a glass, a reaction). Never repeat the same frame.
- The same place, time of day, light and clothes as the original in every beat. Nobody new appears.
- "action": 40-85 words, present tense, one natural flowing moment with subtle living motion (weight shifts, breathing,
  blinks, fabric/hair movement) that fits in about 8 seconds. Do not write the dialogue in it.
  "camera": a smooth, motivated framing with subtle natural movement or calm breathing stillness.
- "image_prompt": @IMGSPEC@
@IMGRULES@

Return JSON: {"beats": [{"n": 1, "shot": "", "action": "", "camera": "", "sound": "", "image_prompt": ""}]}"""


def resplit(llm, proj, beat, chunks, notify=None, cancelled=None):
    """Pictures for the beats a long-dialogue beat is split into. Returns a list of dicts, one per chunk."""
    card = beat.get("scene_card") or {}
    text = "\n".join(f"Beat {i + 1}:\n{c}" for i, c in enumerate(chunks))
    user = fill(RESPLIT, TITLE=proj.get("title") or proj["name"], K=len(chunks), LOCATION=beat.get("location", ""),
                PEOPLE=", ".join(map(str, beat.get("characters", []))), WARDROBE=beat.get("wardrobe", ""),
                ACTION=beat.get("action") or beat.get("summary", ""), CARD=json.dumps(card, ensure_ascii=False),
                SHOT=beat.get("shot", ""), CHUNKS=text, IMGSPEC=IMGSPEC.get(IMAGE_MODEL, IMGSPEC["qwen"]),
                IMGRULES=img_rules())
    try:
        d = chat_json(llm, SYSTEM, user, "beats", notify, cancelled)
        got = {}
        for x in d["beats"]:
            try:
                got[int(x.get("n"))] = x
            except (TypeError, ValueError, AttributeError):
                pass
        if len(got) >= len(chunks):
            res = [dict(got[i + 1]) for i in range(len(chunks))]
            for r in res:
                r["image_prompt"] = img_text(r.get("image_prompt", ""))
            return res
    except Exception:  # noqa: fall back to simple copies below
        if cancelled and cancelled():
            raise
    out = []
    for i, c in enumerate(chunks):
        speaker = c.split(":", 1)[0].split("(")[0].strip() or "the speaker"
        out.append({"shot": "close-up" if i % 2 == 0 else "reverse shot", "camera": beat.get("camera", ""),
                    "sound": beat.get("sound", ""), "image_prompt": beat.get("image_prompt", ""),
                    "action": f"{speaker} speaks; the others listen. " + (beat.get("action", "") if i == 0 else "")})
    return out
