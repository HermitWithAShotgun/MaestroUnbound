# Maestro Unbound

Private fork of [Blizaine/Maestro](https://github.com/Blizaine/Maestro) for HermitWithAShotgun. Maestro is a Pinokio app based on WanGP. This fork keeps upstream's license and attribution intact, including `LICENSE` and `app/LICENSE.txt` (WanGP Non-Commercial Evaluation License 1.1). Modifications here are non-commercial.

`main` began as a full-history mirror of upstream `main`, so a later `git merge upstream/main` stays an ordinary merge. Merged pull requests on this repo add the Unbound fixes on top of that history. New local work still lands through a pull request. `upstream-dev` is a snapshot of upstream's `dev` branch and is not where local fixes land.

## Upstream sync — v4.1.1

This fork is synced to Maestro **v4.1.1**, upstream `main` tip `ae94a2d0da9d8ebf892e00addb0c42dd3da8fb69` ("Release Maestro v4.1.1 with H3 Image VRAM fix"). That is an ordinary merge of `upstream/main`, 14 commits after the v4.0.0 sync at `005186c309f25e2477c57c9cc8a30b3c2fda5183`. `VERSION` is `4.1.1`. `LICENSE` and `app/LICENSE.txt` were left as upstream has them.

One local patch was dropped. The rest still sit beside upstream's changes.

### Dropped: whole-song outline autorepair

`_lah_repair_music_arc_assignments` and `MAESTRO_MUSIC_ARC_AUTOREPAIR` are gone. Upstream commit `1260f0d` ("Add November H3 workflows, Director final takes and video finishing") already repairs a bad `source_event_clips` map. When keys, order, or indices are wrong, planning asks once for a map-only fix and keeps the beats locked. The repaired map is accepted only when each event lands on a beat that actually shows that action. The prompt tells the model not to guess.

The local repair did guess: it dropped unknown ids, filled missing ones between their neighbors, clamped indices, and forced them into source order. That could park a later event on a clip that never performs it, and it ran before the new check, so the focused repair never got a chance. `MAESTRO_STRICT_NARRATIVE=1` no longer has to turn that repair off, because the repair is not there. The switch still turns off the music-narrative filters below.

A boolean or other non-integer index is no longer an immediate hard failure. Upstream sends that map back for the same one-shot repair.

### Kept beside upstream source-action validation

`42a2e41` ("Fix PDD BF16 heads and Director source-action validation") does not replace the H3 music-narrative filters in `music_narrative.py`. It adds two checks the local filters do not do:

- A pronoun can inherit an actor from the immediately previous simple sentence (`The wizard is the star. He is dropping...`). Quotes, directives, coordinated clauses, and sentences with more than one possible character do not carry an actor forward.
- `drops X from Y` and `drops X out of Y` match only when the actor, the object, and the origin agree. Reported, negated, and future mentions do not count.

The local filters still drop repeated walks, camera headings, instruction lines, function-word actors (`for`, `combine`), director-verb style lines, Engrish fragments (`earth move shoots`), and a shot-size label glued to a still life (`Close details: cracked glass, ...`). `MAESTRO_STRICT_NARRATIVE=1` still turns those filters off. `MAESTRO_NARRATIVE_MAX_EVENTS` and `MAESTRO_NARRATIVE_STORY_ORDER` are unchanged.

Other local blocks are unchanged: remote nonce and token guard, physical-ledger skip, clip-field fillers, lyric sync and the Lyrics box, canonical wardrobe, review-shot-prompts, Edit setup & re-plan, per-shot Flux character refs, and `_director_stable_seed`.

## Upstream sync — v4.0.0

The fork's common ancestor with upstream is `05f5677ff30e8fd4d1ad890be8752ee9ef4f6583` ("Organize repository layout and protect private maintainer notes"). The owner's Windows install was already on that commit when the local patches were written. It was upstream `main` at the time (Maestro 3.2.5). Its parent is `78a376fa30baeed361c9a4df34182deee0367cd4` ("Refresh README overview, screenshot and update history"). The layout commit does not change the Python files the first patches touched.

The v4.0.0 sync merged upstream `main` tip `005186c309f25e2477c57c9cc8a30b3c2fda5183` ("Release Maestro v4.0.0 on Main and Dev"). That was an ordinary merge, about 156 commits after `05f5677`. `VERSION` at that sync was `4.0.0`.

No Unbound patch was dropped. Upstream's v4.0.0 changes sit beside the local blocks:

- `source_contract.py` now keeps a few standalone presentation labels, and a line that only says to use the character in the uploaded reference, out of the source-action ledger. That does not replace the H3 music-narrative filters in `music_narrative.py`. Those still drop repeated walks, camera headings, instruction lines, and actorless junk. They also drop a shot-size label glued to a still life (`Close details: cracked glass, ...`), which the v4 ledger filter does not see. `MAESTRO_STRICT_NARRATIVE=1` still turns the local filters off.
- Whole-song outlines can now carry 48 source actions in total, with at most 16 ids on one row (`music_arc.py`, previously 16 total). That cap is separate from `MAESTRO_NARRATIVE_MAX_EVENTS` (default 10), which limits the music-narrative milestone list.
- The physical-state ledger still runs for non-H3 models. The local skip (`MAESTRO_PHYSICAL_LEDGER`) remains. Upstream still passes a literal `-1` seed; `_director_stable_seed` remains.
- Upstream's reviewed scene images are the prepared per-shot uploads used when image generation is off. That is not the Review shot prompts pause.
- An empty whole-song outline now adds a diagnostic when reasoning consumes the token budget. Clip fillers, lyric sync, the remote nonce, and the remote token guard are unchanged.
- Director pipeline routes check Agent Access ownership. The local shot-review approve route uses that same check. A normal browser session is not a restricted agent, so the checkbox, Approve, and Resume behave as before.

The one local call site that changed for the merge is `POST /api/v1/director/pipeline/{pid}/shot-review/approve` in `app/launch.py`: it now calls `_agent_require_director_pipeline` before approving, matching `/continue` and `/stop`.

## Local changes

The earlier helpers start with `_lah_` or `_LAH_`. The OpenCode additions are `_director_stable_seed` and the no-reference branch in `build_character_rules_block`. Defaults match the owner's running install. Set a switch to `0` or `1` in the environment before starting Maestro. `MAESTRO_PHYSICAL_LEDGER` is read when the planner module is imported, so changing it needs a fresh process. The others are read on each call.

### Remote LLM / Ollama (`app/services/llm_service.py`)

- When a remote provider is asked not to think (`enable_thinking` is false) and the request does not already set `reasoning_effort`, the payload sends `reasoning_effort=none`. No switch. Local and non-remote providers are unchanged.
- Each remote request prefixes the first message with a random `[request xxxx]` nonce so a stale prompt cache cannot replay a generation that never stops. `MAESTRO_REMOTE_NONCE=0` disables it.
- Remote non-streaming completions are read as a stream and the connection is closed at `max_tokens + 32`, because some Ollama builds ignore `max_tokens` on `/v1/chat/completions` and hold the only server slot. `MAESTRO_REMOTE_TOKEN_GUARD=0` disables it and uses the original blocking request.

### Music-video planner fallbacks (`app/services/director/planners/music_video.py`)

- The strict `physical_state` continuity ledger is skipped for every video model, the same exception upstream already makes for MiniMax H3. `MAESTRO_PHYSICAL_LEDGER=1` restores the ledger.
- The song-outline token budget is `max(4096, 400 * groups + 2048)` instead of `max(2048, 160 * groups + 1024)`. No switch.
- A missing or unexpected `image_source` becomes `original` on the first clip and `previous` after that. No switch. This still happens when the field fillers below are disabled.
- `_lah_fill_missing_clip_fields` and `_lah_fill_missing_clip_structure` fill incomplete LLM clip rows from an alias, the previous clip, or the clip's own prompt instead of failing the plan. `MAESTRO_STRICT_CLIP_FIELDS=1` disables those fillers.
- Text-only plans with no reference assets repeat the character's full wardrobe in every `video_prompt` and prefer `continuous` continuity unless place, time, or subject actually changes. No switch. MiniMax H3 is left to its own direct-reference rules. This is separate from the character-rules block below, which every planner shares.

### H3 music-narrative order (`app/services/director/music_narrative.py`)

H3 planning extracts ordered story milestones from the brief, assigns each one to a clip, and rejects a clip that performs a later milestone too early. A brief about a woman walking barefoot through a Nordic landscape was split into three milestones: the real walk, a repeat whose actor was parsed as the scenery word "tundra", and a bare "walking" with no actor. The bare one landed on the last clip, so an early `ending_beat` of "walking away" aborted planning at clip 1. Read on each call.

- While the contract is built, a later milestone is dropped when it only repeats an earlier walk, run, jump, leap, swim, sing, or dance. A repeat means the later phrase is contained in the earlier one, or it is a bare motion word such as "walking" or "walks barefoot" with no place or object of its own. A milestone with no actor and at most two meaningful words is dropped. A scenery noun such as "tundra" is not kept as the actor. Boarding, flight, combat, and other non-locomotion milestones are left as they were. `MAESTRO_STRICT_NARRATIVE=1` keeps the upstream milestone list.
- A long prompt-enhancer brief was also inventing milestones out of its own instructions. `shot` in a camera heading (`SHOT SEQUENCE`, `shot list`, `wide shot`, `close-up shot`, an ALL-CAPS label, or a line ending in `:`) is not an attack. Lines that are only imperatives (`begin`, `keep`, `follow`, `use`, `show`, `cut`, and the same kind of camera direction) are skipped when they have no story actor, and those verbs are never kept as the actor. An attack, flight, landing, or boarding milestone with nobody attached is dropped, as is an actorless note whose only content is a bare verb (`drops`, `opening quiet`). A real attack, boarding, or flight by a named actor is kept. `MAESTRO_NARRATIVE_MAX_EVENTS` defaults to 10: weaker extras are dropped until the list fits, but every milestone that still has a real actor is kept even above that number, in source order. Set it to `0` for no cap. `MAESTRO_STRICT_NARRATIVE=1` turns all of this off.
- A function word is not a person. `For the closing image the woman walks…` was stored as M5 with actor `for`, because a capitalized preposition is parsed as a proper name. Closed-class words (prepositions, conjunctions, articles, auxiliaries, and pronouns that are not characters) are never `actor_aliases[0]`. If that scrap was the only subject, the milestone is dropped instead of hard-stopping planning. A later person still owns the verb (`the woman walks`). `with`, `and`, `the`, and `a` are in the same class. `MAESTRO_STRICT_NARRATIVE=1` keeps the upstream actor, including `for`.
- A style instruction is not a cast member and not a milestone. `VISUAL APPROACH AND CONTINUITY` followed by `Combine grounded industrial-war imagery with cosmic Norse mythology:` was stored as source event M1 whose actor was `combine`, because a capitalized sentence-initial instruction is parsed as a proper name and then glued to a later verb (`burns`, `walks`, …). Director verbs at the start of a sentence (`combine`, `reveal`, `establish`, `show`, `cut`, `match`, and the same kind of briefing verb) are never actors. If that sentence has no person, creature, or other resolved subject, it produces no M-event. `Show the sailor boarding the boat` still keeps the sailor. An event that never resolved a cast actor does not hard-stop planning; a real subject plus verb still does. `MAESTRO_STRICT_NARRATIVE=1` keeps the upstream reading, including actor `combine`.
- A noun phrase with a stray verb glued on is not a person. Generated shot text `[Shot 2] At 00:05.200, the camera shifts to a tight macro shot of cracked concrete ruins where earth move shoots emerge in the cracks, small vibrant green leaves pushing upward through the grit.` was not in the brief. `shoots emerge` is new growth, not someone firing, and `earth move` / `shifts` are not actors a later clip has to show before milestone M9. The same rule drops `feel the earth move`, `the camera shifts`, and `the world turn` when no character owns the verb. A later character still owns the real action (`before the woman runs`). `The soldier shoots a gun`, `The ship sails`, and `The woman walks` stay. `MAESTRO_STRICT_NARRATIVE=1` keeps the upstream actors.
- A shot-size label in the same sentence as a still life is not a milestone. This brief produced a usable shot before v4 and then failed planning: `Reveal the scale of the devastation gradually, then cut on the first strong musical accents to close details: cracked glass, abandoned phones, rusted barricades, and a black raven watching from a rusty steel beam. Establish a restrained, ominous pace before the vocals enter.` `close` is also the verb in `closes the gate`, so the still life became source event M2 and the assigned clip had to perform that verb family. The words after the colon are set dressing. `Establish` was also kept as the actor of `enter`, which would require a person named Establish to walk in when the vocals start. Neither is a milestone. `Close shot`, `Tight shot`, `Detail shot`, and `Macro shot` had the same problem through `shot`, which is also the attack verb. `The woman closes the steel gate`, `The sailor opens a door`, `The dancers enter a dance battle`, and a real walk stay. `MAESTRO_STRICT_NARRATIVE=1` keeps the upstream reading. The v4 source-contract presentation filter does not apply here: that ledger uses `E` ids and only drops a few standalone format labels.
- Whole-song outline assignment is no longer repaired locally. See the v4.1.1 sync note. Unknown ids, missing ids, backwards indices, and non-integer indices go through upstream's one-shot `source_event_clips` repair. `MAESTRO_MUSIC_ARC_AUTOREPAIR` is not read.
- The future-order check skips those weak milestones. The same generic ongoing actions do not hard-fail when an earlier clip shows that motion, including when the only match is in `ending_beat`. Climbing, boarding, flight, attack, and the other story actions still hard-fail. The clip that is actually assigned a walk must still show it. `MAESTRO_STRICT_NARRATIVE=1` restores the upstream hard fail for every milestone.
- `MAESTRO_NARRATIVE_STORY_ORDER=0` skips the future-order hard fail entirely, including when strict mode is on. Assigned-action checks and the boarding-state checks still run.

The saved planning checkpoint stores a copy of the contract, but a Retry does not read that copy. Planning builds the contract again from the brief. A cached story arc is reused only when its event ids still match the rebuilt contract; otherwise the arc is planned again. A fresh run is not required for this filter to apply.

### No-reference wardrobe (`app/services/director/policies.py`)

- `build_character_rules_block` used the reference-image character guide even when no photo existed. That guide tells the model not to name garments, so each independent shot invented new clothes. With no reference image, and when the H3 name-preserving rules are not in use, the block now requires one canonical head-to-toe wardrobe copied verbatim into every prompt. Supplied character descriptions are labeled canonical wardrobe text instead of reference-photo text. No switch. This path is separate from the reference-image switch below.

### Canonical wardrobe with a reference (`app/services/director/policies.py`)

- With a reference image, `build_character_rules_block` normally loads `character_identification_rules.md`. That guide bans naming garments because it assumes every later shot still sees the photo. LTX 2.5 uses the reference for the first character image and then follows the text, so hair, clothes, accessories, and implants drift. By default the reference path now keeps the photo for identity (face, build, age, gender) and requires one canonical head-to-toe wording copied into every video prompt where that character appears. A real story costume change is written out in full and then becomes the new wording. H3 name-preserving rules are unchanged. `MAESTRO_CANONICAL_WARDROBE=0` loads the upstream guide again, including its garment ban. Read on each call.
- Image-edit guides such as `flux_image_edit_pass2.md` still tell the image model not to name garments inside an `image_prompt` that edits the reference. Those guides are left alone. The character block tells the planner that the video prompt must repeat the canonical wording anyway.

### Review shot prompts before rendering (`app/services/director_pipeline.py`, `ui/src`)

In the Director setup, under Workflow, there is a checkbox: **Review shot prompts before rendering**. It is off until you turn it on, and the browser remembers that choice. With it off, a run still goes from planning straight into pictures and video.

With it on, and with Auto on, the run writes and polishes every shot, saves that plan, then stops in **Review shot prompts**. Each shot shows its number, time range, the sung line when the song has timed lyrics, and the text that will actually be sent: the image prompt (when this model makes a start picture), any keyframe prompts, the video prompt (or each video part, when a shot has more than one), and a negative prompt only when that shot already has one. **Approve & render** continues from that pause. **Cancel** stops the run and leaves the song, pictures, and settings in place.

Edits are written into the saved pipeline before rendering starts, so a crash or Resume uses the edited wording. Prompt polish runs before the pause, so the text on screen is the polished text. After you change a shot's video wording, that shot is marked as edited and a later model compile uses your sentence instead of rewriting it. Image-only edits stay on the image prompt. Projects sitting in the queue still render on their own, because nothing is watching the chat. Turning Auto off still uses the step-by-step review that was already there; the new pause is the one inside an automatic run.

If a run is cancelled or fails before every shot has a video, the error offers **Review prompts for shots that have not rendered**. Shots that already have a video stay locked. Approve saves those prompts and resumes. The same error also offers **Edit the description and try again**, which returns to the description and keeps the uploaded song, reference picture, and settings.

No environment switch. The checkbox is the switch, and it defaults to off.

The approve route is `POST /api/v1/director/pipeline/{pid}/shot-review/approve`. After the v4.0.0 sync it calls `_agent_require_director_pipeline` first, the same ownership check as the other Director pipeline routes. A browser session skips that check. A restricted Agent Access client can approve only a pipeline it owns.

### Edit setup and re-plan (`ui/src`)

After a Director run finishes, the review screen has **Edit setup & re-plan**. The same button is there after Dashboard **Open & Edit**. It is hidden while a render or the queue is still working.

It uses the same return-to-setup action as **Edit the description and try again**. The song, its analysis, the description, reference pictures, character and location pictures, H3 Omni references, models, LoRAs, and Director settings stay. That includes resolution, aspect, seamless, shot-image guidance, the review-prompts checkbox, clip length, and the H3 switches. The written shot prompts and their pictures are cleared in the chat only, and the setup form is unlocked so the models can be changed. The finished video stays in the gallery. The next Generate starts a new run and does not delete the previous one. A project opened from the Dashboard keeps using the saved song path, so the empty placeholder file is not uploaded again.

### Flux shot references (`app/services/director_pipeline.py`)

- A character photo uploaded in the character-reference slot conditions a Flux start image only when that shot features that person. The shot's saved cast (`_director_subjects_on_screen` / `subjects_on_screen`, including `character_id` such as `char_0`), the reference label, or the image prompt ("character ref 1", "from the reference image" when there is one character photo) is the signal. A shot with no match is generated without that face. Keyframes of the shot use the same set. Dashboard image reruns do too.
- The general/main reference, when the user uploaded one, is still the style image for every shot. Martin left that slot empty. The generated establishing image is still the shared style plate when it was not built from a character photo. When it was, it is passed only to shots of that character, so the face is not edited into the other start frames.
- A location photo with a real label is used only on shots whose location id, environment, or image prompt names that place. A shot that names a location id matching none of the labels gets no location photo. If the shot has no location id and does not name a label, or the location photos have no usable label, every location photo is still attached. Ordinary clip plans do not carry a location id, so one unlabeled location reference continues to condition the whole run.
- MiniMax H3 direct-reference manifests are unchanged. They still send the uploaded character and location images with the shot. This filter is only the Flux/Director path that generates start images.

### Stable Director seed (`app/services/director_pipeline.py`)

- Image generation, video generation, and clip image/video reruns call `_director_stable_seed` instead of a literal `-1`. An explicit `params` seed of `0` or greater is kept. Otherwise the seed is a stable hash of the pipeline id, so shots in one run share a noise base and a rerun of that pipeline repeats it. `MAESTRO_STABLE_SEED=0` restores `-1` on every call, including when `params` already contain a seed. Read on each call.

### Lyric sync and typed lyrics

- When lyric guidance is on, each outline timeline item includes `sung_lyrics` for its own time window, and the outline prompt gets a `LYRIC SYNC` instruction so imagery from a line lands in the clip where it is sung. `app/services/director/lyrics_context.py` uses a matching sync-oriented `lyric_visual_policy`. `MAESTRO_LYRIC_SYNC=0` restores upstream's thematic-inspiration policy and omits `sung_lyrics`.
- The music-video setup has an optional **Lyrics** box. It is saved with the project and comes back with Open & Edit and with Edit setup & re-plan. When it has any lines, those words are the lyric source and are aligned to Whisper's timing. A transcript that shares almost no words with the box still keeps the typed lines, spread across the vocal span. A transcript that repeats the whole sheet in every window is treated the same way, so the lines are not piled into the first shot. If the box is empty, `_lah_align_typed_lyrics` looks in the description: a `Lyrics` or `Song lyrics` heading, a line ending in `lyrics:`, or the first `[Verse]` / `[Chorus]` tag. That description path still needs four lyric lines and a real match, or Whisper is kept. `MAESTRO_TYPED_LYRICS=0` disables the box and the description search. The corrected lines are written onto the run before planning finishes, and again when review is published, including when a prepared revision skips planning. Each shot's Sung lyrics field gets the lines in that shot's time window. A single block that covers the whole song is divided by time instead of being repeated in full. A line edited on a shot in review is the final wording for that shot.
- In that review, each shot's sung line can be edited. Approve saves it with the prompts. If the video prompt already quotes the old line, the quote is updated to match. The line is not pasted into a prompt that did not quote it. On LTX 2.5 and H3 music videos the mouth follows the song audio, not the lyric string. The text still matters for the picture and for any words the prompt already contains.

### Download helper (not part of the app)

`unbound/extras/` holds `maestro_curl_download.py` and `maestro_curl_download.pth`. Those were installed in the Python environment's site-packages on the owner's machine. They are archived here only. The app does not import them. See `unbound/extras/README.md`.

## Maintainer: syncing with upstream

Do this from a clone of this private repo. Merge upstream into `main`. If you are not ready to update `main`, do that merge on a branch first.

```bash
git remote add upstream https://github.com/Blizaine/Maestro.git   # once
git fetch upstream
git checkout main
git merge upstream/main
```

Upstream history is already this repo's history, so the merge is a normal fast-forward when nobody has committed on `main`. If a local pull request has been merged into `main`, git will merge and may conflict.

Conflicts usually sit inside the `_lah_` / `_LAH_` blocks, `_director_stable_seed`, the no-reference branch of `build_character_rules_block`, or the few call sites next to them (`reasoning_effort`, the remote completion request, `ignore_physical_state_ledger`, the outline prompt, clip-row validation, `lyric_visual_policy`, the generation `"seed"` fields). Keep both sides when upstream changed surrounding code and the local block still applies. Re-read the switches above after a messy merge so a conflict resolution does not drop an env-var check.

Do not put a local clamp back in front of `EventMapRepairRequired` in `music_video.py`. The v4.1.1 sync removed that guess so a bad `source_event_clips` map can take upstream's one-shot repair.

Then:

```bash
python -m py_compile app/services/llm_service.py \
  app/services/director/planners/music_video.py \
  app/services/director/music_narrative.py \
  app/services/director/lyrics_context.py \
  app/services/director/policies.py \
  app/services/director_pipeline.py
python tests/test_unbound_local_fixes.py
python tests/test_unbound_shot_review.py
python tests/test_director_lyrics_context.py
node tests/ui/director_replan.cjs
```

Optional: `git fetch upstream dev && git push origin FETCH_HEAD:upstream-dev` to refresh the `upstream-dev` branch. Do not merge `dev` into `main` unless you mean to.

Do not rewrite or squash upstream commits. Do not replace `LICENSE` or `app/LICENSE.txt`.
