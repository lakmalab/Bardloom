# BardLoom

Turn a story into a storyboard, stills and AI video clips, on your own PC or with cloud services. BardLoom is a fork of the repo Clapboard (https://github.com/ratneshjha/Clapboard). Current version: **v7y**.

Your story -> beats -> dialogue -> stills -> MiniMax H3 clips (ComfyUI or fal.ai) -> one finished film.

![BardLoom Plan & Shoot](docs/Screenshot%202026-12-25%20185827.png)

## What it does
- **Plans the film.** The writer reads your story and splits it into beats (scenes). In narrative mode it decides how many scenes the story needs; in timer mode you choose the length.
- **Sets a consistent video look.** Choose from illustrated animation styles or realistic live-action looks, preview each style with a sample image, or keep the writer's choice and edit a custom style prompt.
- **Writes the dialogue** (English by default, any language) and keeps each scene's speech to about 10 seconds, the most one video clip can carry. Longer exchanges are split into several scenes: the speaker, the reply, a cutaway.
- **Keeps the cast consistent.** Add photos of your characters and places, at several ages if needed. Each scene picks the right ones. A group photo can stand in for several people at once, and a costume plan keeps every character's clothes the same until the story changes them.
- **Makes the stills** with Qwen-Image 2.1, P-H3 or Ideogram. The writer writes each scene's image prompt in the format that model expects.
- **Makes the video clips** with a MiniMax H3 workflow in ComfyUI, then joins them into one film.
- **Plans the music.** The Music tab writes a score plan with ready-to-paste MiniMax Music prompts.
- **Keeps shots cutting together.** Each place gets a fixed layout, each scene says who stands where (180-degree rule), and a director pass picks shot size, angle, camera move and clip length.
- **Lets you test before you spend.** Draft clips at a small size, a risk score that flags the hardest shots, and a continuity check that can add a bridging shot.
- **Keeps voices and finishes the film.** Voice samples keep each person's voice, subtitles come out as an `.srt`, and **Export for editor** hands the clips, an EDL and a shot list to DaVinci Resolve.
- You can upload your own start image for any clip.

Clapboard itself is a small app that runs on your computer and opens in your browser. The writer can be Ollama (offline), Gemini, or any NVIDIA / OpenAI-compatible service. The pictures and video are made either by **ComfyUI on your own PC** or by **cloud services** (fal.ai for video, Ideogram for stills), so a strong graphics card is optional.

## Choose your setup
| | On your own PC | Cloud (no strong PC needed) |
|---|---|---|
| **Writer** | Ollama, or Gemini | Gemini (free tier), or an NVIDIA / OpenAI-compatible API |
| **Video clips** | ComfyUI with a MiniMax H3 workflow | fal.ai key (MiniMax H3 or H3 Max Turbo) |
| **Stills** (optional) | ComfyUI with a Qwen, P-H3 or Ideogram workflow | Ideogram API key |
| **You pay** | Electricity and a graphics card with plenty of memory | Per clip and per still; a spending cap in Setup stops a run before it goes over |
| **Good for** | Many clips, full control, no bills | A laptop, a Mac, or trying it before you invest in a PC |

You can mix them, for example Ollama for writing and fal.ai for video. Cloud setup is in "Cloud rendering" below.

## What you need
- **Windows:** Python 3 installed (tick "Add Python to PATH" when you install it). `start.bat` does the rest.
- **Mac and Linux:** Python 3 too, but there is no start script yet and the author has only tested on Windows. The steps are in "Quick start". Without a strong graphics card, use the cloud setup.
- **Own PC setup:** ComfyUI, running (default `http://127.0.0.1:8188`), with a MiniMax H3 video workflow and, for stills, a Qwen, P-H3 or Ideogram image workflow.
- **A writer:** Ollama with a model, or an API key for Gemini or an NVIDIA / OpenAI-compatible service.

## Quick start
**Windows installer (easiest).** Open **Releases**, download `ClapboardSetup-<version>.exe` and run it. No Python needed. Windows may show a blue "Windows protected your PC" screen because the installer is not signed: click **More info**, then **Run anyway**. Start Clapboard from the Start Menu. A small black window opens and your browser shows the app; close the black window to quit. Your projects, settings and API keys are kept in `%APPDATA%\Clapboard\data`, so updating or uninstalling never deletes them. To update, run the newer installer over the old one.

*Coming from the zip version?* Copy your old `data` folder into `%APPDATA%\Clapboard\` (paste this in the File Explorer address bar to get there), so it becomes `%APPDATA%\Clapboard\data`.

**Portable zip.** The release also has `Clapboard-<version>-windows-portable.zip`: unzip it anywhere and run `Clapboard.exe`. If a folder named `data` sits next to `Clapboard.exe`, the app uses it, so the whole thing can live on a USB drive.

**From source on Windows.**
1. Click the green **Code** button, then **Download ZIP**, and extract it. (Or download the zip from **Releases**.)
2. Double-click `start.bat`. The first start creates a Python environment and installs a few small packages (needs internet). Your browser opens `http://127.0.0.1:7860`.
3. Open the **Setup** tab: choose a writer, press **Save**, then **Test writer**. Set the ComfyUI URL and upload your workflows.
4. Follow "Making a film" below.

**Mac or Linux from source:** extract the zip, open a terminal in the folder and run:
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
Then open `http://127.0.0.1:7860` in your browser. Next time, run the second and fourth lines only.

The app keeps your projects, settings and API keys in a `data` folder: next to the app when run from source, in `%APPDATA%\Clapboard\data` when installed. Never share or upload that folder.

## Writer (Setup tab)
| Writer | What you need | Notes |
|---|---|---|
| Gemini | API key from Google AI Studio, model `gemini-4-hydrogen` | Recommended. Free tier has limits; Google may use free-tier text. Thinking: low = fastest. |
| Ollama | Ollama running, model `director` | Offline. Slower, especially the first call while the model loads. |
| Local OpenAI-compatible | llama.cpp, LM Studio or another server, URL and model | Setup > Writer > **Fill in llama.cpp** fills `http://127.0.0.1:8080/v1`. No key is needed; set context size in the server when it starts. |
| NVIDIA / OpenAI | API key, URL, model | Reasoning is switched off for Nemotron so it answers directly. |

Press **Save**, then **Test writer**. Do this before planning a film.

The "Second pass" checkbox re-checks logic and dialogue. It is off by default because it roughly doubles writing time.

## Making a film
1. **Story tab**: add a photo for every character and place. For a childhood photo use the same name and choose age
   "child". Write your story, choose the length, press the break-into-beats button.
   ![Story tab](docs/Story-Building.webp)
2. **Storyboard tab**: scenes are written a few at a time. Open a scene and **click the characters and places** that
   should be in it (they are pre-selected by name and age). Keeping 2-4 per scene works best; 9 pictures is the limit.
   ![Storyboard tab](docs/storyboard.webp)
3. Check the dialogue, tick **Approved** (or Approve all).
4. Render **scenes 1 and 2 first** and watch them (as drafts if you like). Then **Render remaining** and **Join film**.

Only the selected pictures are sent to MiniMax. A scene marked "continue" also has the previous clip's last frame
pinned as its first frame, so render scenes in order. A change of age always starts a new shot. If chained clips get
soft, use a **Match** start or start every clip from its approved still (see "Sharper joins between clips").
Scenes with a child are kept age-appropriate and rendered without any LoRA. Body-shape LoRAs are never applied.

## ComfyUI
- Default URL `http://127.0.0.1:8188`. Start ComfyUI before rendering.
- Setup -> MiniMax video lets you choose the current H3 Image-to-Video workflow or the earlier H3 Reference-to-Video workflow. Both are included in `default_workflows/`. To use a changed current workflow: Workflow -> Export (API), then upload it in the MiniMax section.
- The Denoising steps setting offers 8-step Turbo or 20-step standard sampling for the current workflow, and 2, 4 or 8 steps for the earlier workflow. The earlier workflow's 8-step mode needs the [Ref2V Turbo LoRA](https://huggingface.co/lightx2v/Minimax-h3-Turbo/resolve/main/minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors) installed in `ComfyUI/models/loras/`. The 20-step current mode bypasses its 8-step Turbo LoRA.
- The app writes its own MiniMax prompt, so the workflow's prompt upsampler is skipped.
- Setup lists the workflow's LoRAs. Untick any you don't want applied to every clip.

## Features in detail

### Choose the image model for the stills
Setup -> "Image model for the stills": Qwen-Image 2.1, P-H3 image or Ideogram. Set it before writing the scripts; the writer then writes each scene's image prompt for that model. Prompts you already wrote still work with any model, and "Rewrite image prompts" redoes them for the model you picked.

- **Qwen-Image 2.1:** each still (from scene 2) uses the previous scene's selected still as picture 1, then the selected people, then places if a slot is free. Map enough "Reference image" slots in Setup (3 for two people). Untick "Still follows the previous scene's still" when the place or time changes. "Qwen stills" makes the missing ones in order. "Redo stills from this scene onward" remakes the rest after you change one.
- **P-H3 image:** upload your P-H3 API workflow in the "Image workflow (P-H3 image)" slot and check Picture 1 to 9. Prompts follow MiniMax's edit guide: one paragraph that defines `<Subject N>` / `<Picture N>`, states the target image and how each subject is preserved, then the scene. When a still follows the previous one, the previous still is Picture 1.
- **Ideogram (JSON prompt):** the writer writes every scene's image prompt as an Ideogram 4.0 JSON object (high_level_description, style_description, compositional_deconstruction with background and elements). The app checks and tidies it before sending (key order, upper-case hex colours, bbox 0-1000 with Y first, no code fences, 9000-character cap) and puts it into the prompt box of your Ideogram workflow (Setup -> Image workflow (Ideogram)). Ideogram has no reference photos, so fill in each character's **Look** in the cast. Optional: layout boxes (bbox) and Ideogram width / height. Format source: https://docs.ideogram.ai/prompting/json-prompting

### Your own start image
"Upload my own start image" in a scene: your picture becomes the still and the clip opens on it.

### Group photo reference
Cast -> Type "Group photo (several people)", then list the people left to right: `Ishaan (man), Ria (woman), Kabir (man)`. A scene where all of them appear uses that one picture (stills and MiniMax video); scenes with only some of them use their separate photos.

### Costume plan
Story tab -> Costumes. The writer decides each character's outfits (A, B, C) once; every scene then names an outfit letter per person and the clothes are copied word for word from the list into the scene's Wardrobe, the still prompts (Qwen, P-H3) and the MiniMax video prompt. Edit the list or pick another outfit per scene in the scene drawer. For a film that is already planned: "Let the writer decide the costumes" / "Choose outfits for every scene", then "Rewrite image prompts".

### Sets and staging (v7f)
Shots cut together only when the room and the people stay in the same place. On the Story tab, **Plan positions and shots** makes the writer decide, once:
- **The set of each place:** where the door, window and furniture are. Every scene in that place copies the same sentence.
- **Who stands where in each scene:** left, centre or right of the frame, near or far, facing which way. Two people who talk keep their sides in every shot, singles included (the 180-degree rule). Someone moves only when the story says so.
- **Shot size and angle for every scene:** an establishing wide shot when the place changes, no three shots of the same size in a row, singles or over-the-shoulder for dialogue, a close-up for the emotional peak.

You can edit the sets in the box and change size, angle, side, facing and pose in each scene. A change to a person's position carries on to the later shots of that scene. The sentences are copied word for word into the Qwen, P-H3 and Ideogram still prompts and the MiniMax video prompt. Press **Rewrite image prompts** after planning.

### Camera movement and shot type (v7g)
Every scene now has **size, angle, shot type** (single, two-shot, group, over-the-shoulder, point of view, insert) and **camera move** (static, push in, pan, tracking, handheld and so on) as dropdowns. The writer plans them with the staging, and the storyboard cards show them as short tags (WS, MCU, CU, OTS). Camera moves go into the video prompt only, not the still.

### Director pass (v7l)
After the scenes are written, a second writer call reads each scene and its neighbours and picks **shot size, angle, shot type, camera move and clip length**, with a one-line reason shown on the scene. It runs automatically after planning (switch on the Story tab) or from Tools -> **Director pass: choose the camera for each scene**. Shots you set by hand are never changed.

### Add a shot here (v7g)
Open any scene and press **+ Shot after**. The new shot starts in the same place with the same people, outfits and positions, so you can add a cutaway or a reaction without redoing the staging.

### Export for editor (v7g)
**Export for editor** on the Storyboard tab builds one zip: the chosen clips named in story order (`001_title.mp4`), a `.edl` timeline, `shotlist.csv` (shot size, angle, type, move, dialogue, prompts for every scene) and the chosen stills. In DaVinci Resolve use File, Import, Timeline, then pick the `.edl`; clips are matched by file name. The download starts when the zip is ready. Scenes without a video yet are listed in the zip's `README.txt`.

### Clip length per scene (v7h)
Every scene uses the film's default clip length (Story tab, "Seconds per video clip") unless you change it. Open a scene and choose **Clip length** (3 to 20 seconds) in the Script section; scenes you changed show a small "6 s" tag. The setting is used when that scene is rendered, in the film's total length, in the music timing, and for the dialogue check: the scene tells you how many seconds its dialogue needs, and "Split long dialogue" uses the scene's own length. Check which clip lengths your MiniMax workflow accepts; very long clips may not render as expected.

### Full-length outfit photos (v7i)
A headshot gives the face; a full-length photo gives the clothes. On the Story tab, open **Headshot & scene references**, and under a person's photo choose the outfit letter (the same A, B, C as in the Costumes box) and press **+ Add** to upload a full-length photo wearing that outfit. When a scene uses that outfit, the photo is sent right after the face photo. The prompts tell the model which picture is the face and which is the outfit, and to copy every garment, colour, shade and accessory (a scarf stays on if the photo shows it). If the written costume and the photo differ, the photo wins. A scene whose outfit has no photo still uses the written costume. If the workflow has too few picture slots, the outfit photos are dropped first, so the faces are always sent.

### Costume plan switch (v7j, updated v7y)
On the Story tab, under Costumes, untick **Let the writer plan the costumes when I plan the film**. The writer then invents no clothes, even when a costume list is already saved. The list stays available but is ignored until you ask the writer for costumes again. Wardrobe and outfit choices stay empty, and the clothes come from your photos (add full-length outfit photos under each person). After switching it off on an existing film, press **Rewrite image prompts**, then remake the stills and clips.

### Stills and places (v7v)
Setup has a project-wide switch for whether each still looks at the previous scene's still, plus a per-scene switch. Turn chaining off to make every still from the character and place references. Chained stills can resend headshots; reference-only stills put the place photo first and keep it when workflow slots are full. A **previous changed** badge marks a still made from an older version of the prior still. The Story tab's **Locations used** panel groups places, copies an image prompt and adds or replaces a place photo.

### Local writers and Hindi screens (v7v–v7y)
Ollama models that support reasoning can use Off, Low, Medium or High. llama.cpp, LM Studio and other local OpenAI-compatible servers can be filled in from Setup; their context size is set when the server starts. Use the **हिन्दी** button in the header to translate the interface, then **English** to switch back.

### One still at a time, with approval (v7j)
Tools -> **Make the next still (one at a time, you approve each)** makes the still for the first scene you have not approved, and only that scene. It will not start the next one until you open the scene, pick the take you like and press **Approve this still**. Each scene has a Still bar under its picture (Make still, x4 takes, My own image, Approve this still). Making a new image, or choosing another take, removes the approval. Scene cards show "still ok" once approved, and the top bar counts approved stills. "Make stills for scenes without one" still makes them all at once.

### Dialogue limit
A video clip carries about 10 seconds of speech (roughly 20 words, 2 to 3 short sentences). The planner splits longer exchanges, and "Split long dialogue" does the same for a film you already planned.

### Music tab
"3 · Music" reads your scenes and writes a score plan: cues (scene ranges with times), a MiniMax Music style prompt and a structure (lyrics box, tags only) for each, plus level and fades. Edit any cue; there are copy buttons for each box.

### Voice samples (v7m)
On the Story tab, under a person's photo, add a **5 to 15 second voice sample** in the same language as the dialogue: one clear, calm sentence with no background sound. Every scene where that person speaks sends the sample to MiniMax H3 as `<Audio n>`, so the voice stays the same from clip to clip. Without a sample, H3 invents a voice each time.

### Subtitles (v7m)
Tools -> **Make subtitles (.srt)** writes a subtitle file timed from your clips, optionally translated into another language, and a copy of the film with the subtitles inside.

### Continuity check and "Add a shot to fix this" (v7m, v7n)
Storyboard tab -> Tools -> **Check continuity**. A script supervisor read of the written scenes lists problems such as clothes, props, light, time and screen side, with a suggested fix. They appear in the **Continuity notes** card above the scenes. Click a scene number to open it.
- **Add a shot to fix this** asks the writer for one short bridging shot (3 to 6 seconds, for example "Maya walks into the changing room"), planned from the shots before and after and from the note. Nothing is added until you confirm. The shot is inserted in the right place with the same people and positions, gets the outfit that makes the cut work, and is written as a normal scene. It starts unapproved, so nothing renders until you read it and tick Approved. Delete it if you don't like it.
- **Ignore** hides a note you decide is not a mistake. Notes stay until you run the check again, and they follow their scenes when shots are added.

### Draft clips, risky-shot tests and a clearer prompt (v7o)
Based on the "plan, lock, test, generate, review, fix" method in the MiniMax H3 director workflow notes.
- **Draft, then final.** *Draft clip* renders the scene small (Setup > MiniMax video > Draft width and height, 1344 × 768 by default) so you can check the shot quickly. *Make this draft final* renders the same shot again at full size with the **same seed**. On the board, *Draft remaining* drafts every scene without a clip, and *Make N drafts final* upgrades them in story order, so each final continues from the previous final. *Join film* asks before joining drafts and makes a rough cut.
- **Test the hardest shots first.** Every scene gets a risk score: three or more people, tracking, handheld, orbit or crane moves, hands and objects in the action (handing over, picking up, riding, falling), two speakers in one clip, dialogue that fills the clip, a child or teen, and anything you mark **★ Key scene**. Risky scenes show a ⚠ badge with the reasons. *Test the N riskiest first* drafts up to five of them, each on its own from the references, even if the scene normally continues the previous clip.
- **Playback order and an Avoid line.** For clips of 6 seconds or more, the action is written with times, such as (0-3s) … (3-6s) … (6-8s). Every video prompt now ends its shot with an *Avoid* line: extra people, changes of clothing, mirrored positions, undescribed cuts, on-screen text, plus anything you list under **Always avoid** on the Story tab. Turn the times off in Setup if you prefer the old wording.

### Sharper joins between clips (v7p)
Pinning the last frame of a clip as the next clip's first frame copies its softness, and the loss builds up over a chain. Two fixes:
- **Start every clip from its approved still** (Tools menu, a project switch). A scene with an approved still opens on that still instead of the previous clip's last frame. Stills already follow each other, so positions stay aligned, and a still is sharper than a decoded video frame. Scenes without an approved still keep their normal start.
- **Match start** (per scene, or *All scenes: Match start* in Tools). The clip starts fresh and sharp from your references, nothing is pinned, and the previous clip's last frame is added only as a *guide* picture: keep the place, who stands where, their clothes and the light, but not the framing or softness. Join does not drop a frame for these scenes. If the previous clip has not been rendered yet, the scene says so.

### Speech and language fixes (v7p)
- **Only the project's language is spoken.** When a scene has dialogue, a quoted line inside "What happens" (for example `He says: 'Everything here is dry'`) is replaced by "speaks the line given in the dialogue", so the video model no longer says it a second time in English. The prompt also states that everyone speaks only the project's language. Quotes that are not speech, such as a sign, are left alone.
- **No invented speech.** Each dialogue line gets a time slot in the clip (estimated at about 2.2 words a second, with a short lead-in before the first line), and the prompt says the dialogue lines are the only speech: nobody says anything before the first line, between lines or after the last one. The soundscape asks for no voices apart from the dialogue, and a voice sample is never repeated back. If lines drift, adjust `SPEECH_LEAD_IN`, `SPEECH_GAP` and the words-per-second rate near the top of the speech section in `h3.py`.
- **Older projects with voice samples open again.** A voice sample saved in an older format no longer raises an error when the project loads; it is converted and saved back.
- **If extra speech still appears:** render the scene once without that character's voice sample (a different, clearer sample usually fixes it), and change verbs like "explains" or "argues" in "What happens" to physical actions such as "stands", "looks" or "gestures".

### Cloud rendering, no strong PC needed (v7q)
Setup has a **Cloud rendering** card. Tick *Render video on fal.ai* to make the clips with MiniMax H3 (or H3 Max Turbo) on fal.ai instead of ComfyUI, and/or *Make stills with the Ideogram API*. Paste your keys (they stay in `data/config.json`), pick a draft size and a final size, and set a **spending cap** in dollars. The board then shows "about $X" for the scenes still to render, and a run stops when the next clip would pass the cap. The app counts what it sent; your provider's bill is the real total.
- Prices were read from fal.ai and Ideogram on 17-18 Dec 2026 and are only an estimate. You can override any of them in `data/config.json` under `cloud.prices` (for example `"h3:2K": 0.13` or `"still": 0.06`).
- fal.ai has no first-frame input. *Continue* and *Start from approved still* therefore give the picture to the model as one more reference, the way Match does. It follows closely, but not to the exact frame, and a cloud clip is never trimmed at the join.
- The Ideogram API takes one character photo, so only the first person in a scene is held to their photo. The app's JSON image prompt is turned into plain sentences for the API.
- Check the MiniMax H3 licence for your region before you publish what you make.
- Tested against stand-in fal.ai and Ideogram services, not the live ones. If fal's file storage refuses an upload, the pictures are sent inside the request instead.

### Cleaner clip prompts (v7q)
The film's style text may no longer name a character or say what anyone wears (a sentence that does is dropped, so "the red of Maya's clothing" can't end up in every scene), and a clip's description loses "Cut to ..." sentences and "now wearing ..." changes, because one clip is one continuous shot. The writer is told the same.

### Quality and finishing tools (v7r)
- **What went wrong?** Open a scene with a clip, pick *Face drifted*, *Wrong outfit*, *Positions flipped* or *Extra speech* and press *Fix and render again*. Only that scene's prompt gets the matching correction (face and outfit also make it start fresh from the references instead of carrying on from the last frame; extra speech also leaves out the voice samples). The correction stays on the scene until you press *remove them*. A "Important:" prompt line is added, so a hand-edited prompt (prompt override) ignores it.
- **Chain limit** (Setup > MiniMax video, default 2): no more than two clips in a row carry on from the one before. The next one starts fresh with the previous last frame as a guide (Match), and the count starts again after it.
- **Rendered length check:** each new clip's real length is compared with the planned seconds. A clip clearly shorter than planned gets a "⚠ short" tag and a warning in its scene.
- **End every clip on the next scene's approved still** (Tools menu, off by default): the next still goes into the prompt as the final frame and as a reference picture. In ComfyUI it is also pinned as the last frame of the clip. That last-frame pin has only been tested on the graph the app builds (a second *Add Guide* node, frame -1), not in a real ComfyUI run. If your *MiniMax H3 Add Guide* node reads the frame number differently, leave this off.
- **Join options** (Tools menu): a dip to black between clips (the film keeps its length, so subtitles stay in time) and a music file under the whole film: looped, lowered, ducked under speech and faded out at the end. The music plan itself is still written on the Music tab.
- **Upscale x2** on a clip: a smooth resize with a light sharpen using ffmpeg. It is not an AI upscaler, and it makes no extra detail. Frame interpolation is not included: the join converts every clip to the film's frame rate, so it would change nothing in the film.
- **Outfit photos** now show their clothing next to the letter, with warnings for two photos with the same letter, a letter missing from the costume list, and an outfit with no photo.
- **"The writer chose:"** shows under the Visual style box when you left it empty. A "What happens" text that is really an image prompt gets a warning and is never used in the video prompt.

## Known limits
- Image models do not always obey positions. Staging makes the prompts consistent, but if a still flips the people, use a place photo for that location and remake that still.
- Voices stay the same only for people who have a voice sample (Story tab, under their photo). Without one, H3 invents the voice each time.
- **Match** start asks the video model to use the previous frame as a guide only; if positions still drift, start from the approved still instead. A clip that starts from a fresh still or a Match start cuts rather than carrying on the exact motion of the one before.
- Drafts only change the picture size, not the number of sampling steps. If a final looks different from its draft, render it again.
- Faces and clothes can drift over long "continue" chains; use a new shot every few scenes.
- Long films are planned in chunks, so planning takes several writer calls. A small Ollama context size can cut a plan short; raise "Context size" in Setup (for example 32768) for long stories.
- Cloud rendering has only been tested against stand-in fal.ai and Ideogram services, not the live ones, and the app has only been run on Windows. Tested with the author's own ComfyUI workflows. Your workflows may need their fields mapped in Setup.

## If writing fails
The red message says which service failed and why. The last raw reply is saved in `data/last_reply.txt`.
- "rate limited / 429": the free limit is used up. Wait, or switch the Writer.
- "model is thinking" for several minutes: use thinking level low (Gemini) or a smaller / non-thinking model.

## Building the installer yourself
The repository builds the Windows installer on GitHub, so you don't need a Windows PC for it. Open the **Actions** tab, choose **Build Windows installer** and press **Run workflow**, or push a tag such as `v7y` to also publish a release. The run builds with PyInstaller (`clapboard.spec`), checks that the program starts and answers (`Clapboard.exe --selftest` and a start-up check), builds `installer.iss` with Inno Setup, and attaches the installer and a portable zip. On Windows, run `build-windows.bat` to build locally; it creates a `.venv-build` environment and uses Inno Setup if installed. To build by hand: `pip install -r requirements.txt pyinstaller`, then `pyinstaller clapboard.spec --noconfirm`, then `ISCC installer.iss`. The `CLAPBOARD_DATA` environment variable points the app at another data folder.

## Updating
With the Windows installer, just run the newer installer. For the zip version:
1. Close the app.
2. Copy your old folder (`clapboard`, or `local-director` if you downloaded it before the rename) somewhere safe (backup).
3. Unzip the new files over the old folder. Keep your `data` folder - it holds your projects and settings.
4. Double-click `start.bat`.

## Changelog
- **v7y** Turning costume planning off now ignores an existing costume list without deleting it; video prompts preserve each person's own clothes when no written costume or outfit photo is selected. Added a **Locations used** panel, combined clip starts/ends, fades and music in **Film settings**, and added an interface language switch for Hindi.
- **v7w–v7x** Scene editing can stay beside the storyboard, with a size control and Escape to close. Tools are grouped, finish actions have a menu, and local Ollama reasoning levels are available.
- **v7v** Still chaining can be switched off for the whole project, headshots can be resent on chained stills, and place photos are sent first and kept when picture slots fill. Still staleness is shown. Extra-speech fixes start with a fresh seed; no-dialogue prompts keep mouths closed. Added a llama.cpp preset and clearer local-server context-size guidance.
- **v7u** The app is now called **Clapboard** (it was Local Director), with a **Windows installer** and a portable zip built by GitHub, a data folder in `%APPDATA%\Clapboard\data` for the installed app, a second launch that just reopens the running app, and a free-port fallback if 7860 is busy. Three fixes: changing the fade or volume in *Join options* no longer wipes the music file, so the film keeps its music; typing letters instead of a number there gives a clear message instead of a server error; and *Extra speech* and *Positions flipped* fixes keep the clip's seed, so only that problem changes (*Face drifted* and *Wrong outfit* still start fresh).
- **v7t** A cut-off Ollama reply is now checked: if the model is stuck repeating itself or filling the window with blank lines (a bigger context size cannot help that), the app asks again without Ollama's forced-JSON mode, and the message says what happened. The cut-off text is saved in `data/last_cut_off_reply.txt`.
- **v7s** Fix for "Ollama ran out of room before finishing": the reply limit now fits what is left of the context window after the story and rules, and a cut-off plan is retried with fewer beats per call instead of failing. If the window is too small for the request, the message says to raise Context size in Setup > Writer (32768 if your card allows).
- **v7r** What went wrong? fixes, chain limit, rendered-length check, end-on-next-still option, join fades and music bed, upscale x2, outfit label warnings, "The writer chose" line, image-prompt guard.
- **v7q** *Cloud rendering* (fal.ai video, Ideogram stills, cost line on the board, spending cap) and cleaner clip prompts (no characters or clothes in the style text, no "Cut to" or "now wearing" inside one clip).
- **v7p** *Start every clip from its approved still* (project switch) and a *Match* start (fresh clip, previous last frame only as a guide), to stop the softness that builds up when clips are chained. Speech fixes: only the project's language is spoken, dialogue lines get time slots and the prompt forbids other speech, and projects with an older voice-sample format load again.
- **v7o** Draft and final clips (same seed), a risk score with ⚠ badges and *Test the riskiest first*, ★ Key scene, times inside the action for clips of 6 s or more, and an Avoid line (with a film-wide *Always avoid* box).
- **v7n** Continuity notes get an **Add a shot to fix this** button (the writer plans one short bridging shot, only after you confirm) and an **Ignore** button. Notes remember their scenes by id, so the numbers stay right after shots are added.
- **v7m** Voice samples: add a 5-15 second voice sample to a person's photo (same language as the dialogue) and every scene where they speak sends it to MiniMax H3 as `<Audio n>`, so the voice stays the same. Subtitles: Tools -> Make subtitles writes an `.srt` timed from your clips, optionally translated, and a copy of the film with the subtitles inside. Continuity check: a script-supervisor read of the written scenes with a fix for each problem.
- **v7l** Director pass: after the scenes are written, a second writer call reads each scene and its neighbours and picks size, angle, shot type, camera move and clip length, with a one-line reason. Runs automatically after planning (switch on the Story tab) or from Tools. Shots you set by hand are never changed.
- **v7k** The place picture is no longer dropped when people and outfit photos fill the workflow's slots; Qwen is told which picture is the location; the picture list names each picture (face, clothes with outfit letter, place).
- **v7j** Switch to turn the writer's costume plan off. One still at a time with Approve this still.
- **v7i** Full-length outfit photos per outfit, used for the clothes while the headshot is used for the face.
- **v7h** Clip length per scene, with the film's default used when you don't change it.
- **v7g** New layout: collapsible sections (open and closed state is remembered), a two-pane scene editor, film-frame storyboard cards with shot tags. Camera move and shot type dropdowns, **+ Shot after**, and **Export for editor** (clips, EDL, shot list).
- **v7f** Sets and staging: a fixed layout per place, fixed positions per scene (180-degree rule), and varied shot sizes and angles.
- **v7e** Costume plan: locked outfits per character, copied into every prompt.
- **v7d** Ideogram image model with JSON prompts.
- **v7c** Group photo reference.
- **v7b** Automatic splitting of speech longer than one clip, plus a "Split long dialogue" button.
- **v7a** Narrative mode: the writer decides the number of scenes.
- **v7** Music tab.
- **v6** P-H3 image model beside Qwen; upload your own start image.
- **v5** Chained Qwen stills; long films planned in chunks.

## Contributing and safety
- Bug reports and ideas are welcome: open an Issue. Never post API keys, your `data` folder or private workflow files in an Issue.
- Use photos of real people only with their permission.

## License
MIT. See [LICENSE](LICENSE). The software is provided "as is", without warranty of any kind.

No model weights are included. You must obtain each model or service yourself and follow its license and terms, which may limit commercial use or where it can be used. MiniMax H3 and P-H3 exclude the US, EU, UK and South Korea without separate permission. Qwen-Image 2.1 is non-commercial without a separate license. Ideogram and LTX have their own commercial conditions.




python -m venv .venv
call .venv\Scripts\activate
pip install -r requirements.txt
python app.py
